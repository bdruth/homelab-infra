"""Refresh one approved publication. No document, permission or database writes."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import UUID

HERE = Path(__file__).resolve().parent
TARGET = Path("/opt/appflowy-publish/document.json")
LIMIT = 8 * 1024 * 1024


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def revision(config):
    # All parameters are root-owned. Keep them separate from the editable body.
    sql = """
    BEGIN READ ONLY;
    SET LOCAL statement_timeout = '3s';
    SELECT json_build_object('updated', extract(epoch from c.updated_at),
        'published', p.updated_at, 'length', c.len, 'version', c.version,
        'sequence', c.source_seq_no,
        'inline', case when c.len > 0 then encode(c.blob,'base64') end)
    FROM af_collab c
      JOIN af_workspace w ON w.workspace_id=c.workspace_id
      JOIN af_published_collab p ON p.view_id=c.oid AND p.workspace_id=c.workspace_id
      JOIN af_folder_view f ON f.workspace_id=c.workspace_id AND f.view_id=c.oid
    WHERE c.workspace_id=:'workspace' AND c.oid=:'view' AND c.partition_key=0
      AND c.deleted_at IS NULL AND c.len BETWEEN 0 AND 8388608
      AND w.deleted_at IS NULL AND f.layout=0
      AND p.unpublished_at IS NULL AND p.publish_name=:'slug'
      AND p.created_at=:'published'::timestamptz
      AND p.snapshot->>'namespace'=:'namespace'
      AND p.metadata#>>'{view,last_edited_time}'=:'edited'
      AND NOT EXISTS (SELECT FROM af_folder_view_deletion d
                      WHERE d.workspace_id=c.workspace_id AND d.view_id=c.oid);
    ROLLBACK;
    """
    args = ["podman", "exec", "-i", "appflowy-cloud-postgres-1", "psql",
            "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres"]
    for k in ("workspace", "view", "slug", "namespace", "published", "edited"):
        args.extend(["-v", f"{k}={config[k]}"])
    result = subprocess.check_output(args, input=sql.encode(), timeout=6)
    return json.loads(result) if result.strip() else None


def load_state(config, rev):
    if rev["length"]:
        # Legacy bincode format: two length-prefixed vectors and version byte.
        raw = base64.b64decode(rev["inline"])
        offset = 8 + int.from_bytes(raw[:8], "little")
        size = int.from_bytes(raw[offset:offset+8], "little")
        require(len(raw) == rev["length"] == offset + 8 + size + 1
                and raw[-1] == 0 and size > 0, "unknown inline encoding")
        return raw[offset+8:-1]

    import boto3
    import compression.zstd as zstd
    from botocore.config import Config
    # Keep credentials in this process only. The reader container has no access.
    settings = json.loads(subprocess.check_output([
        "podman", "inspect", "appflowy-cloud-appflowy_cloud-1",
        "--format", "{{json .Config.Env}}"], timeout=4))
    env = dict(x.split("=", 1) for x in settings if x.startswith("APPFLOWY_S3_"))
    require(env["APPFLOWY_S3_MINIO_URL"].rstrip("/") == config["endpoint"]
            and config["endpoint"].startswith("https://")
            and env["APPFLOWY_S3_BUCKET"] == config["bucket"], "storage changed")
    client = boto3.client("s3", endpoint_url=config["endpoint"],
        region_name=env["APPFLOWY_S3_REGION"] or "us-east-1",
        aws_access_key_id=env["APPFLOWY_S3_ACCESS_KEY"],
        aws_secret_access_key=env["APPFLOWY_S3_SECRET_KEY"],
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4",
                      connect_timeout=3, read_timeout=4, retries={"max_attempts": 0}))
    key = f"collabs/{UUID(config['workspace'])}/{UUID(config['view'])}/encoded_collab.v1.zstd"
    obj = client.get_object(Bucket=config["bucket"], Key=key)
    require(obj["ContentLength"] <= LIMIT and
            obj["LastModified"].timestamp() + 1 >= rev["updated"], "object pending")
    with zstd.ZstdFile(obj["Body"]) as stream:
        data = stream.read(LIMIT + 1)
    require(0 < len(data) <= LIMIT, "invalid document size")
    return data


def candidate(config, state):
    # The decoder has no inherited credentials, groups or access to the DB.
    body = subprocess.check_output(
        [HERE / "venv/bin/python", "-IB", HERE / "render.py", config["root"]],
        input=state, timeout=8, cwd="/", env={}, user="nobody", group="nogroup",
        extra_groups=(), stderr=subprocess.DEVNULL)
    require(len(body) < LIMIT, "snapshot too large")
    page = config["envelope"].copy()
    page["document"] = json.loads(body)
    return json.dumps(page, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def replace(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        path = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o400)
            subprocess.run(["setfacl", "-m", "u:101:r--", path], check=True)
            os.fsync(out.fileno())
            os.replace(path, target)
        finally:
            path.unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def refresh(config, target, cache, force=False):
    original = target.read_bytes()
    page = json.loads(original)
    current = page.pop("document")
    require(page == config["envelope"] and page["view"]["viewId"] == config["view"]
            and page["publishName"] == config["slug"] and page["namespace"] == config["namespace"]
            and current["raw"]["data"]["page_id"] == config["root"], "identity changed")
    before = revision(config)
    if before is None:
        return "publication inactive"
    # An S3 overwrite can leave every af_collab column unchanged. Read the
    # saved bytes each tick, and cache only the conversion to web blocks.
    state = load_state(config, before)
    marker = digest(json.dumps(before, sort_keys=True).encode()) + digest(state)
    if not force and cache.exists() and 0 <= time.time() - cache.stat().st_mtime < 300:
        if cache.read_text() == marker + digest(original):
            return "unchanged"
    data = candidate(config, state)
    if data != original and before["length"] == 0:
        require(load_state(config, before) == state, "object changed during refresh")
    require(before == revision(config) and target.read_bytes() == original,
            "page changed during refresh")
    if data != original:
        replace(target, data)
    cache.write_text(marker + digest(data))
    return "updated" if data != original else "unchanged"


if __name__ == "__main__":
    try:
        result = refresh(json.loads((HERE / "config.json").read_bytes()), TARGET, HERE / "last")
        if result != "unchanged":
            print(result)
    except Exception as exc:
        print("Refresh failed", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

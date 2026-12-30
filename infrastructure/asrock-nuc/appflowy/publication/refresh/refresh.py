"""Refresh explicitly published documents in the approved workspace. No document, permission or database writes."""
import base64
from functools import lru_cache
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
PAGES = Path("/opt/appflowy-publish/pages")
# -I excludes the script directory. Load only our root-owned helper.
sys.path.insert(0, str(HERE))
from render import envelope
LIMIT = 8 * 1024 * 1024


class ObjectStorageUnavailable(Exception):
    """The object store returned a temporary gateway error."""


def storage_retry_stamp():
    runtime = os.environ.get("RUNTIME_DIRECTORY")
    return Path(runtime) / "storage-unavailable" if runtime else None


def retry_ready():
    marker = storage_retry_stamp()
    if marker is None:
        return True
    try:
        age = time.time() - marker.stat().st_mtime
    except FileNotFoundError:
        return True
    return not 0 <= age < 90


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


# Both the discovery and the final validation use the same publication gate.
# The pinned OSS build may not materialize a folder projection for new views.
ACTIVE = """
    FROM af_published_collab p
      JOIN af_workspace w ON w.workspace_id=p.workspace_id
      JOIN af_workspace_namespace n ON n.workspace_id=p.workspace_id
      JOIN af_collab c ON c.workspace_id=p.workspace_id AND c.oid=p.view_id
      LEFT JOIN af_folder_view f ON f.workspace_id=p.workspace_id AND f.view_id=p.view_id
    WHERE p.workspace_id=:'workspace' AND n.namespace=:'namespace'
      AND w.deleted_at IS NULL AND w.hard_delete_started_at IS NULL
      AND p.unpublished_at IS NULL
      AND p.metadata#>>'{view,view_id}'=p.view_id::text
      AND p.metadata#>>'{view,layout}'='0'
      AND (f.view_id IS NULL OR f.layout=0)
      AND c.deleted_at IS NULL AND c.partition_key=0 AND c.len BETWEEN 0 AND 8388608
      AND NOT EXISTS (SELECT FROM af_folder_view_deletion d
                      WHERE d.workspace_id=c.workspace_id AND d.view_id=c.oid)
"""


def query(config, select, single=False):
    sql = "BEGIN READ ONLY; SET LOCAL statement_timeout = '3s'; " + select + ACTIVE
    args = ["podman", "exec", "-i", "appflowy-cloud-postgres-1", "psql",
            "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres",
            "-v", f"workspace={config['workspace']}", "-v", f"namespace={config['namespace']}"]
    if single:
        sql += " AND p.view_id=:'view' AND p.publish_name=:'slug'"
        args.extend(["-v", f"view={config['view']}", "-v", f"slug={config['slug']}"])
    result = subprocess.check_output(args, input=(sql + "; ROLLBACK;").encode(), timeout=6)
    return [json.loads(line) for line in result.splitlines()]


def publications(config):
    return query(config, "SELECT json_build_object('view', p.view_id, 'slug', p.publish_name)")


def revision(config):
    rows = query(config, """
    SELECT json_build_object('updated', extract(epoch from c.updated_at),
        'published', to_char(p.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        'edited', p.metadata#>>'{view,last_edited_time}', 'name', p.metadata#>>'{view,name}',
        'modified', p.updated_at, 'length', c.len, 'version', c.version,
        'sequence', c.source_seq_no,
        'inline', case when c.len > 0 then encode(c.blob,'base64') end)
    """, single=True)
    require(len(rows) <= 1, "ambiguous publication")
    return rows[0] if rows else None


@lru_cache(maxsize=1)
def storage(endpoint, bucket):
    # The timer starts a fresh process for each tick.
    import boto3
    from botocore.config import Config
    # Keep credentials in this process only. The reader container has no access.
    settings = json.loads(subprocess.check_output([
        "podman", "inspect", "appflowy-cloud-appflowy_cloud-1",
        "--format", "{{json .Config.Env}}"], timeout=4))
    env = dict(x.split("=", 1) for x in settings if x.startswith("APPFLOWY_S3_"))
    require(env["APPFLOWY_S3_MINIO_URL"].rstrip("/") == endpoint
            and endpoint.startswith("https://")
            and env["APPFLOWY_S3_BUCKET"] == bucket, "storage changed")
    return boto3.client("s3", endpoint_url=endpoint,
        region_name=env["APPFLOWY_S3_REGION"] or "us-east-1",
        aws_access_key_id=env["APPFLOWY_S3_ACCESS_KEY"],
        aws_secret_access_key=env["APPFLOWY_S3_SECRET_KEY"],
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4",
                      connect_timeout=3, read_timeout=9, retries={"max_attempts": 0}))


def load_state(config, rev):
    if rev["length"]:
        # Legacy bincode format: two length-prefixed vectors and version byte.
        raw = base64.b64decode(rev["inline"])
        offset = 8 + int.from_bytes(raw[:8], "little")
        size = int.from_bytes(raw[offset:offset+8], "little")
        require(len(raw) == rev["length"] == offset + 8 + size + 1
                and raw[-1] == 0 and size > 0, "unknown inline encoding")
        return raw[offset+8:-1]

    import compression.zstd as zstd
    from botocore.exceptions import ClientError
    client = storage(config["endpoint"], config["bucket"])
    key = f"collabs/{UUID(config['workspace'])}/{UUID(config['view'])}/encoded_collab.v1.zstd"
    try:
        obj = client.get_object(Bucket=config["bucket"], Key=key)
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status in (502, 503, 504):
            raise ObjectStorageUnavailable(status) from exc
        raise
    require(obj["ContentLength"] <= LIMIT and
            obj["LastModified"].timestamp() + 1 >= rev["updated"], "object pending")
    with zstd.ZstdFile(obj["Body"]) as stream:
        data = stream.read(LIMIT + 1)
    require(0 < len(data) <= LIMIT, "invalid document size")
    return data


def candidate(config, state, rev):
    # The decoder has no inherited credentials, groups or access to the DB.
    body = subprocess.check_output(
        [HERE / "venv/bin/python", "-IB", HERE / "render.py"],
        input=state, timeout=8, cwd="/", env={}, user="nobody", group="nogroup",
        extra_groups=(), stderr=subprocess.DEVNULL)
    require(len(body) < LIMIT, "snapshot too large")
    page = envelope(config["namespace"], config["slug"], config["view"], rev["name"])
    page["document"] = json.loads(body)
    edited = int(rev["edited"])
    require(edited > 0, "invalid edit time")
    header = json.dumps({"published": rev["published"], "edited": edited}, separators=(",", ":"))
    data = json.dumps(page, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))
    return (header + "\n" + data).encode()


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


def existing(target):
    try:
        return target.read_bytes()
    except FileNotFoundError:
        return b""


def refresh(config, target, cache, force=False):
    original = existing(target)
    before = revision(config)
    if before is None:
        return "publication inactive"
    # An S3 overwrite can leave every af_collab column unchanged. Read the
    # saved bytes each tick, and cache only the conversion to web blocks.
    state = load_state(config, before)
    identity = [config["namespace"], config["workspace"], config["view"], config["slug"], before]
    marker = digest(json.dumps(identity, sort_keys=True).encode()) + digest(state)
    if not force and cache.exists() and 0 <= time.time() - cache.stat().st_mtime < 300:
        if cache.read_text() == marker + digest(original):
            return "unchanged"
    data = candidate(config, state, before)
    if data != original and before["length"] == 0:
        require(load_state(config, before) == state, "object changed during refresh")
    require(before == revision(config) and existing(target) == original,
            "page changed during refresh")
    if data != original:
        replace(target, data)
    cache.write_text(marker + digest(data))
    return "updated" if data != original else "unchanged"


def refresh_all(config, pages=PAGES, cache_dir=HERE):
    # Only database discovery under the pinned workspace can select documents.
    # Never follow page links or derive filenames from human-editable slugs.
    active = publications(config)
    keep = set()
    failed = updated = 0
    for entry in active:
        try:
            view = str(UUID(entry["view"]))
            target = pages / (view + ".json")
            keep.add(target)
            result = refresh(dict(config, view=view, slug=entry["slug"]),
                             target, cache_dir / ("last-" + view))
            if result == "publication inactive":
                keep.discard(target)
            elif result == "updated":
                updated += 1
        except ObjectStorageUnavailable:
            raise
        except Exception as exc:
            # A bad document must not delay updates to unrelated publications.
            print("Page refresh failed", type(exc).__name__, file=sys.stderr)
            failed += 1
    for path in pages.glob("*.json"):
        if path not in keep and len(path.stem) == 36:
            try:
                view = str(UUID(path.stem))
            except ValueError:
                continue
            path.unlink(missing_ok=True)
            (cache_dir / ("last-" + view)).unlink(missing_ok=True)
    if updated:
        print("Updated", updated, "of", len(active), "publications")
    require(not failed, "some pages failed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--retry-ready"]:
        try:
            sys.exit(0 if retry_ready() else 1)
        except OSError:
            print("Refresh failed: cannot check the storage retry marker", file=sys.stderr)
            sys.exit(255)
    try:
        refresh_all(json.loads((HERE / "config.json").read_bytes()))
    except ObjectStorageUnavailable as exc:
        print("Refresh failed: object storage HTTP", exc.args[0], file=sys.stderr)
        marker = storage_retry_stamp()
        if marker is not None:
            try:
                marker.touch()
            except OSError:
                print("Refresh failed: cannot set the storage retry marker", file=sys.stderr)
        sys.exit(os.EX_TEMPFAIL)
    except Exception as exc:
        print("Refresh failed", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

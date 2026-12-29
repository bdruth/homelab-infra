#!/usr/bin/env python3
"""Capture a private AppFlowy checkpoint from one PostgreSQL snapshot."""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from uuid import UUID


POSTGRES = "appflowy-cloud-postgres-1"
CLOUD = "appflowy-cloud-appflowy_cloud-1"
READ_ONLY = "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=120000"
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
SNAPSHOT_PATTERN = re.compile(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+")
GIB = 1024**3

REFERENCES = """
SELECT json_build_object(
  'snapshot', pg_export_snapshot(),
  'captured_at', transaction_timestamp(),
  'collabs', COALESCE(
    (SELECT json_agg(json_build_array(workspace_id, oid) ORDER BY workspace_id, oid)
       FROM af_collab WHERE deleted_at IS NULL AND COALESCE(len, 0) = 0), '[]'::json),
  'attachments', COALESCE(
    (SELECT json_agg(json_build_array(workspace_id, file_id, file_size) ORDER BY workspace_id, file_id)
       FROM af_blob_metadata WHERE status = 0), '[]'::json),
  'published', COALESCE(
    (SELECT json_agg(json_build_array(workspace_id, s3_key) ORDER BY workspace_id, s3_key)
       FROM af_published_blob_ref), '[]'::json)
);
"""


class BackupError(Exception):
    """A failure that is safe to report without exposing data or credentials."""


def dump_and_references(archive):
    """Read references and export pg_dump from the same transaction snapshot."""
    psql = [
        "podman", "exec", "-i", "-e", READ_ONLY, POSTGRES,
        "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres",
    ]
    with subprocess.Popen(
        psql, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    ) as transaction:
        try:
            transaction.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n" + REFERENCES)
            transaction.stdin.flush()
            if not select.select([transaction.stdout], [], [], 125)[0]:
                raise BackupError("PostgreSQL did not return the backup snapshot.")
            refs = json.loads(transaction.stdout.readline())
            snapshot = refs.pop("snapshot")
            if not SNAPSHOT_PATTERN.fullmatch(snapshot):
                raise BackupError("PostgreSQL returned an invalid snapshot identifier.")
            with archive.open("xb") as output:
                subprocess.run(
                    [
                        "podman", "exec", "-e", READ_ONLY, POSTGRES,
                        "pg_dump", "-Fc", "-Z1", "--no-privileges", "--lock-wait-timeout=5s",
                        "--snapshot", snapshot, "-U", "postgres", "-d", "postgres",
                    ],
                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                    check=True, timeout=180,
                )
            if not archive.stat().st_size:
                raise BackupError("PostgreSQL returned an empty archive.")
        finally:
            # Closing psql rolls back the read-only transaction and releases the snapshot.
            transaction.stdin.close()
            try:
                transaction.wait(timeout=10)
            except subprocess.TimeoutExpired:
                transaction.kill()
                transaction.wait()
    return refs


def private_store(path):
    """Create the job's dedicated directory or validate its existing ownership."""
    if not path.is_absolute():
        raise BackupError("The backup store must be an absolute path.")
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise BackupError("The backup store must be private and owned by the backup account.")


def source_client():
    from boto3 import Session
    from botocore.config import Config
    from botocore.exceptions import ClientError

    settings = json.loads(subprocess.check_output(
        ["podman", "inspect", "--format", "{{json .Config.Env}}", CLOUD],
        stderr=subprocess.DEVNULL, timeout=15,
    ))
    config = dict(item.split("=", 1) for item in settings if "=" in item)
    endpoint = urlsplit(config["APPFLOWY_S3_MINIO_URL"])
    if (
        config.get("APPFLOWY_S3_USE_MINIO", "").lower() != "true"
        or endpoint.scheme != "https"
        or not endpoint.hostname
        or not endpoint.hostname.endswith(".cusack-ruth.name")
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.path not in ("", "/")
        or endpoint.query
        or endpoint.fragment
    ):
        raise BackupError("The AppFlowy object endpoint is outside the expected HTTPS scope.")
    bucket = config["APPFLOWY_S3_BUCKET"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]+[a-z0-9]", bucket):
        raise BackupError("AppFlowy returned an invalid bucket configuration.")
    s3 = Session(
        aws_access_key_id=config["APPFLOWY_S3_ACCESS_KEY"],
        aws_secret_access_key=config["APPFLOWY_S3_SECRET_KEY"],
        region_name=config.get("APPFLOWY_S3_REGION") or "us-east-1",
    ).client(
        "s3", endpoint_url=endpoint.geturl(), config=Config(
            signature_version="s3v4", connect_timeout=5, read_timeout=15,
            retries={"total_max_attempts": 2, "mode": "standard"}, s3={"addressing_style": "path"},
        ),
    )
    return s3, bucket, ClientError


def collab_key(workspace, object_id):
    return f"collabs/{UUID(workspace)}/{UUID(object_id)}/encoded_collab.v1.zstd"


def read_identity(s3, bucket, key, client_error):
    try:
        reply = s3.head_object(Bucket=bucket, Key=key)
    except client_error as error:
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status == 404:
            return None
        raise BackupError("Object metadata could not be read.") from None
    return reply["ContentLength"], reply["ETag"], reply["LastModified"], reply.get("VersionId")


def attachment_identity(s3, bucket, workspace, file_id, size, client_error):
    prefix = f"{UUID(workspace)}/"
    if not file_id or "/" in file_id or not isinstance(size, int) or size < 0:
        raise BackupError("The database contains an invalid active attachment reference.")
    candidates = [prefix + file_id]
    parent, sep, name = file_id.partition("_")
    if sep and name:
        try:
            folder = UUID(parent)
        except ValueError:
            pass
        else:
            if str(folder) == parent:
                candidates.append(f"{prefix}{parent}/{name}")
    found = []
    for key in candidates:
        identity = read_identity(s3, bucket, key, client_error)
        if identity is not None:
            found.append((key, identity))
    if not found and sep:
        # For older clients that used a non-UUID directory, recover the exact key
        # by prefix and the same parent/file metadata mapping the server uses.
        try:
            pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
            for page in pages:
                for entry in page.get("Contents", []):
                    key = entry["Key"]
                    parts = key.removeprefix(prefix).split("/")
                    if len(parts) == 2 and all(parts) and "_".join(parts) == file_id:
                        identity = read_identity(s3, bucket, key, client_error)
                        if identity is not None:
                            found.append((key, identity))
        except client_error:
            raise BackupError("An older attachment reference could not be resolved.") from None
    if len(found) != 1 or found[0][1][0] != size:
        raise BackupError("An active attachment is missing, ambiguous, or has an unexpected size.")
    return found[0]


def matching_objects(refs, s3, bucket, client_error, allowed_missing):
    """Collect version and length evidence before reading any payloads."""
    missing = []
    objects = {}

    def add(key, kind, identity):
        if identity is None:
            raise BackupError("A required object is absent.")
        if key in objects:
            existing = objects[key]
            if existing["identity"] != identity:
                raise BackupError("An object changed while resolving database references.")
            existing["kinds"].add(kind)
        else:
            objects[key] = {"identity": identity, "kinds": {kind}}

    for workspace, object_id in refs["collabs"]:
        key = collab_key(workspace, object_id)
        identity = read_identity(s3, bucket, key, client_error)
        if identity is None and UUID(workspace) != UUID(object_id):
            missing.append(key)
        else:
            add(key, "collab", identity)
    if missing:
        if len(missing) != len(set(missing)):
            raise BackupError("The database contains duplicate unresolved collab references.")
        digest = hashlib.sha256(("\n".join(sorted(missing)) + "\n").encode()).hexdigest()
        if len(missing) != 3 or digest != allowed_missing:
            raise BackupError(f"{len(missing)} unexpected offloaded collabs are missing.")
    for workspace, file_id, size in refs["attachments"]:
        key, identity = attachment_identity(s3, bucket, workspace, file_id, size, client_error)
        add(key, "attachment", identity)
    for _, key in refs["published"]:
        if not isinstance(key, str) or not key or any(ord(char) < 32 for char in key):
            raise BackupError("The database contains an invalid publication object reference.")
        add(key, "published", read_identity(s3, bucket, key, client_error))

    captured = datetime.fromisoformat(refs["captured_at"]).replace(microsecond=0)
    if captured.utcoffset() is None:
        raise BackupError("The PostgreSQL snapshot timestamp has no time zone.")
    if any(item["identity"][2] >= captured for item in objects.values()):
        raise BackupError("A required object changed too close to the database snapshot. Retry the backup.")
    return objects, missing


def save_object(directory, number, key, item, s3, bucket, client_error):
    size, etag, modified, version = item["identity"]
    conditions = {"VersionId": version} if version and version != "null" else {}
    try:
        reply = s3.get_object(Bucket=bucket, Key=key, IfMatch=etag, **conditions)
    except client_error:
        raise BackupError("A required object changed or could not be read.") from None
    name = f"object-{number:06d}.bin"
    digest = hashlib.sha256()
    received = 0
    stream = reply["Body"]
    try:
        if reply["ContentLength"] != size or reply["ETag"] != etag:
            raise BackupError("Object bytes did not match the verified source metadata.")
        with (directory / name).open("xb") as output:
            for block in stream.iter_chunks(chunk_size=256 * 1024):
                received += len(block)
                if received > size:
                    raise BackupError("Object transfer exceeded its declared length.")
                digest.update(block)
                output.write(block)
    finally:
        stream.close()
    if received != size or read_identity(s3, bucket, key, client_error) != item["identity"]:
        raise BackupError("Object identity changed during capture.")
    if "collab" in item["kinds"]:
        subprocess.run(
            ["zstd", "-qt", "--", str(directory / name)], timeout=30, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return {
        "key": key, "file": name, "bytes": size, "sha256": digest.hexdigest(),
        "kinds": sorted(item["kinds"]), "last_modified": modified.isoformat(), "source_version": version,
    }


def write_json(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, indent=2, sort_keys=True)
        file.write("\n")


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def container_generation():
    identity = subprocess.check_output(
        ["podman", "inspect", "--format", "{{.Id}}|{{.Image}}|{{.State.StartedAt}}|{{.State.Running}}",
         POSTGRES, CLOUD],
        stderr=subprocess.DEVNULL, text=True, timeout=15,
    ).splitlines()
    if len(identity) != 2 or any(not item.endswith("|true") for item in identity):
        raise BackupError("The AppFlowy database and server must both be running.")
    return identity


def capture(directory, allowed_missing):
    generation = container_generation()
    refs = dump_and_references(directory / "database.dump")
    s3, bucket, client_error = source_client()
    objects, missing = matching_objects(refs, s3, bucket, client_error, allowed_missing)
    total = sum(item["identity"][0] for item in objects.values())
    if shutil.disk_usage(directory).free < total + GIB:
        raise BackupError("The backup store lacks room for the captured objects and a free-space reserve.")
    destination = directory / "objects"
    destination.mkdir(mode=0o700)
    manifest = [
        save_object(destination, number, key, objects[key], s3, bucket, client_error)
        for number, key in enumerate(sorted(objects), 1)
    ]
    write_json(directory / "references.json", refs)
    write_json(destination / "manifest.json", manifest)
    write_json(directory / "checkpoint.json", {
        "format": 1, "captured_at": refs["captured_at"], "objects": len(manifest),
        "object_bytes": total, "approved_missing_collabs": sorted(missing),
    })
    digest_lines = [
        f"{sha256(directory / name)}  {name}"
        for name in ("checkpoint.json", "references.json", "database.dump", "objects/manifest.json")
    ]
    digest_lines.extend(f"{row['sha256']}  objects/{row['file']}" for row in manifest)
    (directory / "SHA256SUMS").write_text("\n".join(digest_lines) + "\n", encoding="utf-8")
    if container_generation() != generation:
        raise BackupError("The AppFlowy server or database changed during capture.")
    return len(manifest), total, len(missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("--approved-missing-file", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        private_store(args.store)
        allowed_missing = None
        if args.approved_missing_file:
            private = args.approved_missing_file.lstat()
            if args.approved_missing_file.is_symlink() or private.st_uid != os.geteuid() or private.st_mode & 0o077:
                raise BackupError("The missing-document policy file must be private.")
            allowed_missing = args.approved_missing_file.read_text(encoding="utf-8").strip()
            if not SHA256_PATTERN.fullmatch(allowed_missing):
                raise BackupError("The missing-document policy must contain a SHA-256 digest.")
        with tempfile.TemporaryDirectory(prefix=".capture-", dir=args.store) as tmp:
            directory = Path(tmp)
            count, total, missing = capture(directory, allowed_missing)
            subprocess.run(["tar", "-C", directory, "-cf", "-", "."], check=True)
        print(f"AppFlowy backup prepared with {count} objects, {total} object bytes, and {missing} approved absences.",
              file=sys.stderr)
        return 0
    except BackupError as error:
        print(error, file=sys.stderr)
    except Exception as error:  # Do not print exception contents containing private source data.
        print(f"AppFlowy backup failed: {type(error).__name__}.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

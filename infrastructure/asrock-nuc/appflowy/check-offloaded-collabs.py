#!/usr/bin/env python3
"""Verify archived AppFlowy collab objects required by a restored database."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import UUID


def required_objects(export_path):
    with export_path.open() as export:
        rows = json.load(export)
    if not isinstance(rows, list):
        raise ValueError("invalid restored database export")

    keys = {
        f"collabs/{UUID(workspace)}/{UUID(object_id)}/encoded_collab.v1.zstd"
        for workspace, object_id in rows
    }
    if len(keys) != len(rows):
        raise ValueError("duplicate collab in restored database export")
    return keys


def archive_entries(manifest_path):
    with manifest_path.open() as manifest:
        records = json.load(manifest)
    if not isinstance(records, list):
        raise ValueError("invalid object manifest")

    entries = {record["key"]: record for record in records}
    if len(entries) != len(records):
        raise ValueError("duplicate object key in archive manifest")
    return entries


def verify_object(record, directory, zstd):
    filename = record["file"]
    if not filename or Path(filename).name != filename or filename == "..":
        raise ValueError("object file must be relative to the manifest directory")

    object_path = directory / filename
    if object_path.is_symlink() or not object_path.is_file():
        return "missing_archived_file"

    digest = hashlib.sha256()
    with object_path.open("rb") as payload:
        for chunk in iter(lambda: payload.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != record["sha256"]:
        return "checksum_mismatch"

    check = subprocess.run(
        [zstd, "--quiet", "--test", "--", str(object_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    return "verified" if check.returncode == 0 else "invalid_zstd"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("restored_collabs", type=Path)
    parser.add_argument("object_manifest", type=Path)
    args = parser.parse_args()

    zstd = shutil.which("zstd")
    if zstd is None:
        parser.error("zstd is required")

    try:
        required = required_objects(args.restored_collabs)
        archived = archive_entries(args.object_manifest)
        counts = {
            "required": len(required),
            "missing_from_manifest": len(required - archived.keys()),
            "missing_archived_file": 0,
            "checksum_mismatch": 0,
            "invalid_zstd": 0,
            "verified": 0,
        }
        for key in required & archived.keys():
            result = verify_object(archived[key], args.object_manifest.parent, zstd)
            counts[result] += 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired):
        print("Invalid restore inputs or unreadable archive", file=sys.stderr)
        return 2

    print(json.dumps(counts, sort_keys=True))
    return int(counts["verified"] != counts["required"])


if __name__ == "__main__":
    sys.exit(main())

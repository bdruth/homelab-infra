#!/usr/bin/env python3
"""Verify a published MongoDB archive and its paired OpenSearch snapshot."""

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
from zoneinfo import ZoneInfo


LIVE_ROOT = Path("/srv/graylog-snapshots")
LIVE_VOLUME = "5cb7b5aa-6546-41a0-b3aa-ed7b1df558f7 ext4"
REPOSITORY = "homelab_asrock"
SNAPSHOT_NAME = re.compile(r"graylog-scheduled-(\d{8}t\d{6}z)-[a-f0-9]{6}")
IDENTIFIER = re.compile(r"[-_a-zA-Z0-9]+")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked_type(path, directory=False, private=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode), f"Unexpected file type for {path.name}")
    if private:
        require(
            info.st_uid == 0 and not info.st_mode & 0o077,
            f"Expected root-only ownership and permissions on {path.name}",
        )
    return path


def verify(root, day):
    if root == LIVE_ROOT:
        mount = subprocess.check_output(
            ["findmnt", "--mountpoint", str(root), "-n", "-o", "UUID,FSTYPE"],
            text=True, timeout=10,
        ).strip()
        require(mount == LIVE_VOLUME, "The live Graylog snapshot filesystem is missing or changed")

    paired = checked_type(root / "paired", directory=True, private=True)
    checkpoint = checked_type(paired / day.isoformat(), directory=True, private=True)
    receipt = json.loads(checked_type(checkpoint / "COMPLETE.json", private=True).read_text())
    name = receipt["snapshot"]
    snapshot_time = SNAPSHOT_NAME.fullmatch(name)
    shards = receipt["shards"]
    completed = datetime.fromisoformat(receipt["completed_utc"])
    require(
        receipt["day"] == day.isoformat() and receipt["state"] == "SUCCESS"
        and receipt["repository"] == REPOSITORY and snapshot_time
        and completed.tzinfo is not None and shards["failed"] == 0
        and shards["successful"] == shards["total"] > 0,
        "Invalid paired checkpoint receipt",
    )
    started = datetime.strptime(snapshot_time[1], "%Y%m%dt%H%M%Sz").replace(tzinfo=timezone.utc)
    require(started <= completed and completed.astimezone(ZoneInfo("America/Chicago")).date() == day,
            "Snapshot timestamp or checkpoint date differs from the paired receipt")
    expected_indices = set(receipt["indices"])
    require(expected_indices and len(expected_indices) == len(receipt["indices"]), "Invalid index inventory")

    archive = checked_type(checkpoint / "graylog-mongo.archive.gz", private=True)
    with archive.open("rb") as stream:
        require(stream.read(2) == b"\x1f\x8b", "MongoDB archive is not gzip")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    require(digest == receipt["mongo_archive_sha256"], "MongoDB archive checksum mismatch")

    repository = checked_type(root / "repository", directory=True)
    latest = checked_type(repository / "index.latest")
    pointer = latest.read_bytes()
    require(len(pointer) == 8, "Invalid OpenSearch repository generation pointer")
    generation = int.from_bytes(pointer, "big", signed=True)
    require(generation >= 0, "Invalid OpenSearch repository generation")
    catalog_path = checked_type(repository / f"index-{generation}")
    catalog_bytes = catalog_path.read_bytes()
    catalog = json.loads(catalog_bytes)
    matches = [entry for entry in catalog["snapshots"] if entry["name"] == name]
    require(len(matches) == 1, "Paired snapshot missing or duplicated in the OpenSearch repository")
    snapshot = matches[0]
    identifier = snapshot["uuid"]
    require(snapshot["state"] == 1 and IDENTIFIER.fullmatch(identifier), "Paired snapshot is not successful")
    for prefix in ("snap", "meta"):
        checked_type(repository / f"{prefix}-{identifier}.dat")

    indices = {name: entry["id"] for name, entry in catalog["indices"].items() if identifier in entry["snapshots"]}
    require(set(indices) == expected_indices, "OpenSearch snapshot indices differ from the paired receipt")
    index_root = checked_type(repository / "indices", directory=True)
    for index in indices.values():
        require(IDENTIFIER.fullmatch(index), "Invalid OpenSearch snapshot index ID")
        checked_type(index_root / index, directory=True)

    require(latest.read_bytes() == pointer, "Repository generation changed during verification. Retry while idle.")
    return {
        "day": day.isoformat(),
        "completed_utc": receipt["completed_utc"],
        "snapshot": name,
        "repository_generation": generation,
        "repository_catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
        "mongo_archive_sha256": digest,
        "indices": len(indices),
        "shards": shards["successful"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat, help="Checkpoint date in America/Chicago (YYYY-MM-DD)")
    parser.add_argument("--root", type=Path, default=LIVE_ROOT, help="Root of an explicitly selected restored copy")
    arguments = parser.parse_args()
    try:
        result = verify(arguments.root.resolve(strict=True), arguments.day)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        parser.exit(1, "Verification failed: Could not identify the live snapshot mount\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Verification failed: {error}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

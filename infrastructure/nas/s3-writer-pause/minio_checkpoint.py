#!/usr/bin/env python3
"""Verify one read-only Btrfs snapshot of the stopped MinIO source."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import stat
import subprocess
import sys
import time
from uuid import UUID

import minio_multipart
from minio_multipart import ObservationError


BTRFS = "/sbin/btrfs"
SHARE = Path("/volume1/docker")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
MOUNTINFO = Path("/proc/self/mountinfo")


def btrfs(*args):
    return subprocess.check_output((BTRFS, *args), text=True, stderr=subprocess.PIPE, timeout=6).strip()


def subvolume(path):
    if path.resolve(strict=True) != path or path.lstat().st_ino != 256:
        raise ObservationError("expected an exact Btrfs subvolume root")
    fields = {
        key.strip(): value.strip()
        for key, separator, value in (line.partition(":") for line in btrfs("subvolume", "show", path).splitlines())
        if separator
    }
    return str(UUID(fields["UUID"])), int(fields["Subvolume ID"]), fields


def drive_inodes(share, subvol_id, paths):
    inodes = {}
    mounts = [line.split()[4] for line in MOUNTINFO.read_text().splitlines()]
    for relative in paths:
        drive = share / relative
        info = drive.lstat()
        if any(mount == str(drive) or mount.startswith(str(drive) + "/") for mount in mounts):
            raise ObservationError("a MinIO drive contains a separate mount")
        if (
            drive.resolve(strict=True) != drive or not stat.S_ISDIR(info.st_mode)
            or info.st_ino <= 256 or int(btrfs("inspect-internal", "rootid", drive)) != subvol_id
        ):
            raise ObservationError("a MinIO drive is outside the expected subvolume")
        inodes[str(relative)] = info.st_ino
    if len(inodes) != 8 or len(set(inodes.values())) != 8:
        raise ObservationError("expected eight distinct drive directories in one subvolume")
    return inodes


def stopped_source():
    drives, bindings = minio_multipart.roots(running=False)
    source_uuid, root_id, _ = subvolume(SHARE)
    for drive in drives:
        if btrfs("subvolume", "list", "-o", drive):
            raise ObservationError("a MinIO drive contains a nested subvolume")
    return {
        "boot_id": BOOT_ID.read_text().strip(),
        "source_uuid": source_uuid,
        "source_id": root_id,
        "bindings": [list(binding) for binding in sorted(bindings)],
        "drives": drive_inodes(SHARE, root_id, [drive.relative_to(SHARE) for drive in drives]),
    }


def private_workspace(snapshot):
    workspace = snapshot.parent
    owner = workspace.lstat()
    if (
        snapshot.name != "source" or workspace.parent != SHARE.parent
        or not workspace.name.startswith("@homelab-minio-cutover.")
        or workspace.resolve(strict=True) != workspace
        or not stat.S_ISDIR(owner.st_mode) or owner.st_uid != 0 or owner.st_mode & 0o077
    ):
        raise ObservationError("expected a private root-owned checkpoint workspace")
    return workspace


def arm(snapshot):
    private_workspace(snapshot)
    if snapshot.exists() or snapshot.is_symlink():
        raise ObservationError("checkpoint destination already exists")
    source = stopped_source()
    return {"snapshot": str(snapshot), "armed_at": time.time(), "source": source}


def verify(witness):
    saved = witness.lstat()
    if (
        witness.resolve(strict=True) != witness or not stat.S_ISREG(saved.st_mode)
        or saved.st_uid != 0 or saved.st_mode & 0o077
    ):
        raise ObservationError("expected a private root-owned arm record")
    armed = json.loads(witness.read_text())
    snapshot = Path(armed["snapshot"])
    if witness.parent != private_workspace(snapshot):
        raise ObservationError("the arm record must be stored beside its checkpoint")
    source = stopped_source()
    if source != armed["source"]:
        raise ObservationError("source boot, container generations or drive identities changed")
    snapshot_uuid, root_id, fields = subvolume(snapshot)
    if (
        fields["Parent UUID"] != source["source_uuid"] or snapshot_uuid == source["source_uuid"]
        or btrfs("property", "get", "-ts", snapshot, "ro") != "ro=true"
    ):
        raise ObservationError("checkpoint is not a read-only snapshot of the recorded source")
    created = datetime.strptime(fields["Creation time"], "%Y-%m-%d %H:%M:%S %z").timestamp()
    if not armed["armed_at"] < created <= time.time():
        raise ObservationError("checkpoint was not created after the stopped source was recorded")
    if drive_inodes(snapshot, root_id, source["drives"]) != source["drives"]:
        raise ObservationError("checkpoint drive directories differ from the recorded source")
    deadline = time.monotonic() + 12
    for drive in source["drives"]:
        count = minio_multipart.scan_drive(snapshot / drive, deadline)
        if count["upload_directories"] or count["unexpected"]:
            raise ObservationError("checkpoint contains pending or unrecognized multipart metadata")
    snapshot_after = subvolume(snapshot)
    if (
        stopped_source() != source
        or snapshot_after[:2] != (snapshot_uuid, root_id)
        or snapshot_after[2]["Generation"] != fields["Generation"]
        or btrfs("property", "get", "-ts", snapshot, "ro") != "ro=true"
    ):
        raise ObservationError("source or checkpoint identity changed during verification")
    return {"verified": True, "drives": 8, "snapshot_uuid": snapshot_uuid, "source_uuid": source["source_uuid"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("arm").add_argument("snapshot", type=Path)
    commands.add_parser("verify").add_argument("witness", type=Path)
    args = parser.parse_args()
    try:
        result = arm(args.snapshot) if args.command == "arm" else verify(args.witness)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        result = {"verified": False, "error": str(error) if isinstance(error, ObservationError) else type(error).__name__}
        print(json.dumps(result))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

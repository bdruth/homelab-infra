#!/usr/bin/python3
"""Publish aggregate backup health to the existing local Telegraf intake."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

VOLUME = Path("/srv/graylog-snapshots")
VOLUME_ID = "5cb7b5aa-6546-41a0-b3aa-ed7b1df558f7"
METRICS = Path("/run/homelab-graylog-backup-monitor/metrics.lp")
MAX_AGE = 28 * 60 * 60
GIB = 1024 ** 3


def private_regular(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077


def backup_age(directory, now):
    try:
        candidates = sorted(path for path in directory.iterdir() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.name))
        if not candidates:
            return -1
        latest = candidates[-1]
        summary, archive = latest/"COMPLETE.json", latest/"graylog-mongo.archive.gz"
        if latest.is_symlink() or not (private_regular(summary) and private_regular(archive)):
            return -1
        receipt = json.loads(summary.read_text())
        shards = receipt["shards"]
        if (receipt["state"] != "SUCCESS" or receipt["day"] != latest.name
                or receipt["repository"] != "homelab_asrock"
                or not receipt["snapshot"].startswith("graylog-scheduled-")
                or shards["failed"] or shards["successful"] != shards["total"] or shards["total"] < 1):
            return -1
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != receipt["mongo_archive_sha256"]:
                return -1
        completed = datetime.fromisoformat(receipt["completed_utc"])
        if completed.tzinfo is not None:
            return max(-1, int((now-completed).total_seconds()))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return -1


def read_mount():
    result = subprocess.run(["findmnt","--mountpoint",str(VOLUME),"-n","-o","UUID,FSTYPE"],
                            capture_output=True,text=True,timeout=10,check=False)
    if result.returncode or result.stdout.split() != [VOLUME_ID, "ext4"]:
        return False, -1, -1.0
    size = os.statvfs(VOLUME)
    return True, size.f_bavail * size.f_frsize, 100 * size.f_bavail / size.f_blocks


def make_line(mounted, free_bytes, free_percent, age, timestamp):
    healthy = int(mounted and 0 <= age <= MAX_AGE)
    capacity = int(mounted and free_bytes >= 5 * GIB and free_percent >= 30)
    return (f"graylog_local_backup,service=graylog fresh={healthy}i,capacity_ok={capacity}i,"
            f"age_seconds={age}i,available_bytes={free_bytes}i,available_percent={free_percent:.3f} "
            f"{timestamp}\n")


def main():
    mount, free, percent = read_mount()
    age = backup_age(VOLUME/"paired", datetime.now(timezone.utc)) if mount else -1
    data = make_line(mount, free, percent, age, time.time_ns())
    with tempfile.NamedTemporaryFile(mode="w", dir=METRICS.parent, delete=False) as temp:
        path = Path(temp.name)
        temp.write(data)
        temp.flush()
        os.fchmod(temp.fileno(), 0o644)
    try:
        os.replace(path, METRICS)
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

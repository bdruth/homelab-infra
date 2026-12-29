#!/usr/bin/env python3
"""Observe Synology backups and Volume1 I/O without changing DSM."""

import argparse
import configparser
from datetime import timezone
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import NamedTuple

from run import backup_activity, now, proc_args


TASKS = ("task_14", "task_18", "task_20")
PROC = Path("/proc")
BOOT_ID = PROC / "sys/kernel/random/boot_id"
VOLUME = "/volume1"
BACKUP_PROGRAMS = {b"restic", b"rustic"}
HYPER_BACKUP_PROGRAMS = {b"synoimgbkptool", b"img_backup"}
BACKUP_OPERATIONS = {b"backup", b"check", b"copy", b"forget", b"prune", b"restore"}


class VolumeSample(NamedTuple):
    boot: str
    device: int
    time: float
    read_sectors: int
    written_sectors: int
    busy_ms: int
    backing_busy_ms: tuple[tuple[str, int], ...] = ()


def backing_counters(device):
    seen = {device.resolve(strict=True)}
    pending = list(device.glob("slaves/*"))
    counters = {}
    while pending:
        backing = pending.pop().resolve(strict=True)
        if backing in seen:
            continue
        seen.add(backing)
        counters[backing.name] = int((backing / "stat").read_text().split()[9])
        pending.extend(backing.glob("slaves/*"))
    return tuple(sorted(counters.items()))


def volume_sample():
    mounts = []
    for row in (PROC / "self/mountinfo").read_text().splitlines():
        left, _, right = row.partition(" - ")
        if left.split()[4] == VOLUME:
            mounts.append(Path(right.split()[1]))
    if len(mounts) != 1:
        raise RuntimeError("Volume1 does not have exactly one mounted block device")
    source = mounts[0].stat()
    if not stat.S_ISBLK(source.st_mode):
        raise RuntimeError("Volume1 source is not a block device")
    device = source.st_rdev
    block = Path(f"/sys/dev/block/{os.major(device)}:{os.minor(device)}")
    counters = (block / "stat").read_text().split()
    backing = backing_counters(block)
    return VolumeSample(BOOT_ID.read_text().strip(), device, time.monotonic(),
                        int(counters[2]), int(counters[6]), int(counters[9]), backing)


def local_backup_workers():
    counts = {"rustic_or_restic": 0, "unkeyed_hyper_backup": 0}
    watched_programs = BACKUP_PROGRAMS | HYPER_BACKUP_PROGRAMS
    for task in PROC.glob("[0-9]*"):
        try:
            name = (task / "comm").read_bytes().strip()
            if name not in watched_programs:
                continue
            args = proc_args(task)
        except (FileNotFoundError, ProcessLookupError):
            continue
        exe = args[0].rsplit(b"/", 1)[-1]
        if exe in BACKUP_PROGRAMS and BACKUP_OPERATIONS.intersection(args[1:]):
            counts["rustic_or_restic"] += 1
        if exe in HYPER_BACKUP_PROGRAMS:
            key_position = args.index(b"-k") + 1 if b"-k" in args else len(args)
            if key_position >= len(args) or not args[key_position].isdigit():
                counts["unkeyed_hyper_backup"] += 1
    return counts


def interval(before, after):
    if (before.boot, before.device) != (after.boot, after.device):
        raise RuntimeError("Volume1 device or host boot changed while observing")
    elapsed = after.time - before.time
    reads = after.read_sectors - before.read_sectors
    writes = after.written_sectors - before.written_sectors
    busy = after.busy_ms - before.busy_ms
    old_backing, new_backing = dict(before.backing_busy_ms), dict(after.backing_busy_ms)
    if old_backing.keys() != new_backing.keys():
        raise RuntimeError("Volume1 backing devices changed while observing")
    backing_busy = {name: value - old_backing[name] for name, value in new_backing.items()}
    if elapsed <= 0 or min(reads, writes, busy, *backing_busy.values()) < 0:
        raise RuntimeError("Volume1 interval or counters reset while observing")
    return {"seconds": round(elapsed, 3), "read_bytes": reads * 512, "written_bytes": writes * 512,
            "busy_percent": busy / (10 * elapsed),
            "backing_busy_percent": {name: value / (10 * elapsed) for name, value in backing_busy.items()}}


def observe(count, seconds, max_busy):
    observations = []
    intervals = []
    before = volume_sample()
    for index in range(count + 1):
        activity = backup_activity(TASKS)
        activity["nonterminal"] = {
            task: state if re.fullmatch(r"[a-z0-9_]{1,32}", state) else "unrecognized"
            for task, state in activity["nonterminal"].items()
        }
        observations.append({"hyper_backup": activity, "local_backup_workers": local_backup_workers()})
        if index:
            after = volume_sample()
            intervals.append(interval(before, after))
            before = after
        if index < count:
            time.sleep(seconds)

    reasons = []
    if any(not item["hyper_backup"]["idle"] for item in observations):
        reasons.append("hyper_backup_active_or_unknown")
    if any(any(item["local_backup_workers"].values()) for item in observations):
        reasons.append("local_backup_workers_present")
    if max_busy is not None:
        if any(sample["busy_percent"] > max_busy for sample in intervals):
            reasons.append("volume_busy_above_limit")
        if any(busy > max_busy for sample in intervals for busy in sample["backing_busy_percent"].values()):
            reasons.append("backing_device_busy_above_limit")
    state = "busy" if reasons else "quiet" if max_busy is not None else "observed"
    return {"state": state, "reasons": reasons, "max_busy_percent": max_busy,
            "observations": observations, "intervals": intervals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=3, choices=range(1, 11), metavar="1-10")
    parser.add_argument("--interval-seconds", type=int, default=12, choices=range(1, 61), metavar="1-60")
    parser.add_argument("--max-busy-percent", type=int, choices=range(1, 101), metavar="1-100")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("root access is needed to read DSM and process state")
    try:
        report = observe(args.samples, args.interval_seconds, args.max_busy_percent)
    except RuntimeError as error:
        report = {"state": "unavailable", "reason": str(error)}
    except (OSError, ValueError, IndexError, configparser.Error) as error:
        report = {"state": "unavailable", "reason": type(error).__name__}
    report["observed_utc"] = now().astimezone(timezone.utc).isoformat()
    print(json.dumps(report, sort_keys=True))
    return {"busy": 1, "unavailable": 2}.get(report["state"], 0)


if __name__ == "__main__":
    raise SystemExit(main())

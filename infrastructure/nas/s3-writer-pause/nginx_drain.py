#!/usr/bin/env python3
"""Read-only worker and upstream socket witness for the Synology MinIO proxy."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


DOCKER = "/usr/local/bin/docker"
CONTAINER = "minio-s3-nginx-1"
CONFIG = "/etc/nginx/nginx.conf"
BACKEND_PORTS = {9000, 9001}
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def docker(*args):
    return subprocess.check_output(
        (DOCKER, *args), text=True, stderr=subprocess.PIPE, timeout=8
    ).strip()


def process_start(pid):
    stat = Path(f"/proc/{pid}/stat").read_text()
    # Linux comm can contain spaces and parentheses. Fields after comm start at 3.
    fields = stat.rsplit(") ", 1)[1].split()
    return int(fields[19])


def master():
    fields = docker("inspect", "--format", "{{.Id}} {{.State.Pid}} {{.State.Running}}", CONTAINER).split()
    if len(fields) != 3 or fields[2] != "true" or not re.fullmatch(r"[0-9a-f]{64}", fields[0]):
        raise ValueError("running proxy identity unavailable")
    pid = int(fields[1])
    if pid <= 1:
        raise ValueError("unexpected proxy master PID")
    return {
        "boot_id": BOOT_ID.read_text().strip(),
        "container_id": fields[0],
        "pid": pid,
        "start_ticks": process_start(pid),
    }


def worker_snapshot(identity):
    workers = []
    master_count = 0
    for row in docker("top", CONTAINER, "-eo", "pid,ppid,args").splitlines()[1:]:
        fields = row.split(None, 2)
        if len(fields) != 3:
            raise ValueError("failed to parse Docker process inventory")
        pid, parent = map(int, fields[:2])
        command = fields[2]
        if command.startswith("nginx: master process"):
            master_count += 1
            if pid != identity["pid"]:
                raise ValueError("Docker and native proxy masters differ")
        elif command.startswith("nginx: worker process"):
            if parent != identity["pid"]:
                raise ValueError("proxy worker does not belong to the verified master")
            workers.append({
                "pid": pid,
                "start_ticks": process_start(pid),
                "retiring": "shutting down" in command,
            })
    if master_count != 1 or not workers:
        raise ValueError("expected one master with an observable worker generation")
    return sorted(workers, key=lambda worker: worker["pid"])


def upstream_count(tables):
    """Count outstanding TCP connections to either MinIO upstream port."""
    total = 0
    for table in tables:
        lines = table.splitlines()
        if not lines or not {"rem_address", "remote_address"}.intersection(lines[0].split()):
            raise ValueError("unexpected procfs socket table")
        for row in lines[1:]:
            _, _, remote, state, *_ = row.split()
            if not re.fullmatch(r"[0-9A-Fa-f]+:[0-9A-Fa-f]{4}", remote):
                raise ValueError("unexpected remote endpoint in socket table")
            if not re.fullmatch(r"[0-9A-F]{2}", state):
                raise ValueError("unexpected TCP state in socket table")
            port = int(remote.rsplit(":", 1)[1], 16)
            # Exclude closed, listening, and TIME_WAIT entries. Keep those still
            # connecting, established, or closing with possible data in flight.
            if port in BACKEND_PORTS and state not in {"06", "07", "0A"}:
                total += 1
    return total


def snapshot():
    identity = master()
    prefix = Path(f"/proc/{identity['pid']}/net")
    workers = worker_snapshot(identity)
    outstanding = upstream_count([(prefix / name).read_text() for name in ("tcp", "tcp6")])
    config = docker("exec", CONTAINER, "sha256sum", CONFIG).split()
    if len(config) != 2 or config[1] != CONFIG or not re.fullmatch(r"[0-9a-f]{64}", config[0]):
        raise ValueError("could not verify the mounted configuration digest")
    if master() != identity or worker_snapshot(identity) != workers:
        raise ValueError("proxy process inventory changed while observing")
    return {"master": identity, "workers": workers, "upstream_connections": outstanding,
            "config_sha256": config[0]}


def worker_identity(worker):
    pid, start = worker["pid"], worker["start_ticks"]
    if type(pid) is not int or pid <= 1 or type(start) is not int or start <= 0:
        raise ValueError("invalid saved worker identity")
    if type(worker["retiring"]) is not bool:
        raise ValueError("invalid saved worker state")
    return pid, start


def gate(before, current, expected_config):
    original = {worker_identity(worker) for worker in before["workers"]}
    active = {worker_identity(worker) for worker in current["workers"]}
    if len(original) != len(before["workers"]) or len(active) != len(current["workers"]):
        raise ValueError("duplicate worker identity")
    if not before["workers"] or any(worker["retiring"] for worker in before["workers"]):
        return "pre-reload worker inventory is incomplete"
    if not active:
        return "current worker inventory is incomplete"
    if current["master"] != before["master"]:
        return "proxy master changed"
    before_config = before["config_sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", before_config):
        raise ValueError("invalid saved configuration digest")
    if before_config == expected_config:
        return "expected fence digest matches the pre-reload configuration"
    if current["config_sha256"] != expected_config:
        return "mounted configuration does not match the verified fence"
    if original & active or any(worker["retiring"] for worker in current["workers"]):
        return "a pre-reload or retiring worker still exists"
    if current["upstream_connections"]:
        return "MinIO upstream TCP connections remain"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("capture")
    check = modes.add_parser("check")
    check.add_argument("--before", required=True, type=Path)
    check.add_argument("--expect-config-sha256", required=True)
    args = parser.parse_args()
    try:
        current = snapshot()
        if args.mode == "capture":
            if any(worker["retiring"] for worker in current["workers"]):
                raise ValueError("cannot capture during an existing worker retirement")
            print(json.dumps(current))
            return 0
        if not re.fullmatch(r"[0-9a-f]{64}", args.expect_config_sha256):
            raise ValueError("expected configuration digest must be SHA-256 hex")
        before = json.loads(args.before.read_text())
        blocker = gate(before, current, args.expect_config_sha256)
        print(json.dumps({"drained": blocker is None, "blocker": blocker, "observed": current}))
        return 0 if blocker is None else 1
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"drained": False, "blocker": "observation unavailable",
                          "error_type": type(error).__name__}))
        return 2


if __name__ == "__main__":
    sys.exit(main())

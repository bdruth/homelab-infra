#!/usr/bin/env python3
"""Inspect pending multipart uploads on the eight active Synology MinIO drives."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time


DOCKER = "/usr/local/bin/docker"
ROOT = Path("/volume1/docker/compose/minio-s3")
IMAGE = "sha256:69b2ec208575b69597784255eec6fa6a2985ee9e1a47f4411a51f7f5fdd193a9"
NODES = tuple(f"minio-s3-minio{node}-1" for node in range(1, 5))
VOLUME_PREFIX = "minio-s3_"
HEX_DIRECTORY = re.compile(r"[0-9a-f]{64}")
UPLOAD_DIRECTORY = re.compile(
    r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?:x[0-9]+)?"
)
MAX_ENTRIES = 50000


class ObservationError(ValueError):
    pass


def docker(*args):
    try:
        return subprocess.check_output((DOCKER, *args), text=True, stderr=subprocess.PIPE, timeout=6)
    except subprocess.SubprocessError as error:
        raise ObservationError("could not verify active Docker drive bindings") from error


def checked_node(fields, expected_name, running):
    name, cid, image, pid, started_at, health, status, finished_at, exit_code, oom = fields
    if name != "/" + expected_name or not HEX_DIRECTORY.fullmatch(cid) or image != IMAGE:
        raise ObservationError("a source node differs from its qualified identity")
    if not started_at or started_at.startswith("0001-") or oom != "false":
        raise ObservationError("source generation is missing or failed")
    if running:
        if status != "running" or int(pid) <= 1 or health != "healthy":
            raise ObservationError("a source node is unavailable")
    elif (
        status != "exited" or pid != "0" or not finished_at
        or finished_at.startswith("0001-") or exit_code not in {"0", "143"}
    ):
        raise ObservationError("all source nodes must be gracefully stopped")
    return cid, pid, started_at, finished_at


def roots(*, running=True):
    template = (
        "{{.Name}}|{{.Id}}|{{.Image}}|{{.State.Pid}}|"
        "{{.State.StartedAt}}|{{.State.Health.Status}}|{{.State.Status}}|"
        "{{.State.FinishedAt}}|{{.State.ExitCode}}|{{.State.OOMKilled}}\n{{json .Mounts}}"
    )
    response = docker("inspect", "--format", template, *NODES).splitlines()
    if len(response) != 8:
        raise ObservationError("could not confirm four MinIO nodes")
    live = []
    identities = set()
    bound_paths = set()
    for node, expected_name in enumerate(NODES, 1):
        fields = response[(node - 1) * 2].split("|")
        identity = checked_node(fields, expected_name, running)
        pid = identity[1]
        mounts = json.loads(response[(node - 1) * 2 + 1])
        data_mounts = {
            mount["Destination"]: mount
            for mount in mounts
            if re.fullmatch(r"/data[0-9]+", mount["Destination"])
        }
        if set(data_mounts) != {"/data1", "/data2"}:
            raise ObservationError("unexpected MinIO data mount layout")
        for drive in (1, 2):
            basename = f"data{node}-{drive}"
            volume = VOLUME_PREFIX + basename
            destination = f"/data{drive}"
            point = data_mounts[destination]
            if point["Name"] != volume or point["Type"] != "volume" or not point["RW"]:
                raise ObservationError("unexpected MinIO volume binding")
            info = docker(
                "volume", "inspect", "--format",
                '{{.Driver}}|{{index .Options "type"}}|{{index .Options "o"}}|{{index .Options "device"}}',
                volume,
            ).strip()
            source = ROOT / basename
            if info != f"local|none|bind|{source}":
                raise ObservationError("unexpected native volume source")
            local = source.lstat()
            key = local.st_dev, local.st_ino
            if not stat.S_ISDIR(local.st_mode) or key in bound_paths:
                raise ObservationError("volume does not resolve to its distinct native drive")
            if running:
                mounted = (Path("/proc") / pid / "root" / destination.lstrip("/")).stat()
                if key != (mounted.st_dev, mounted.st_ino):
                    raise ObservationError("active mount does not match its native drive")
            bound_paths.add(key)
            identities.add((*identity, volume, *key))
            live.append(source)
    return live, identities


def scan_drive(drive, deadline):
    metadata = drive / ".minio.sys"
    if not stat.S_ISDIR(metadata.lstat().st_mode):
        raise ObservationError("MinIO metadata directory is not a native directory")
    fmt = (metadata / "format.json").lstat()
    if not stat.S_ISREG(fmt.st_mode) or fmt.st_size == 0:
        raise ObservationError("MinIO drive format metadata is unavailable")
    multipart = metadata / "multipart"
    if not stat.S_ISDIR(multipart.lstat().st_mode):
        raise ObservationError("multipart metadata directory is unavailable")
    counted = {"upload_directories": 0, "with_metadata": 0, "unexpected": 0, "entries": 0}

    def room():
        counted["entries"] += 1
        if counted["entries"] > MAX_ENTRIES or time.monotonic() >= deadline:
            raise ObservationError("multipart metadata inventory exceeded its observation bound")

    if time.monotonic() >= deadline:
        raise ObservationError("multipart metadata inventory exceeded its observation bound")
    with os.scandir(multipart) as namespaces:
        for namespace in namespaces:
            room()
            if not namespace.is_dir(follow_symlinks=False) or not HEX_DIRECTORY.fullmatch(namespace.name):
                counted["unexpected"] += 1
                continue
            with os.scandir(namespace.path) as directories:
                for upload in directories:
                    room()
                    if not upload.is_dir(follow_symlinks=False) or not UPLOAD_DIRECTORY.fullmatch(upload.name):
                        counted["unexpected"] += 1
                        continue
                    counted["upload_directories"] += 1
                    try:
                        file = (Path(upload.path) / "xl.meta").lstat()
                    except FileNotFoundError:
                        continue
                    if stat.S_ISREG(file.st_mode) and file.st_size:
                        counted["with_metadata"] += 1
                    else:
                        counted["unexpected"] += 1
    return counted


def inventory():
    drives, before = roots()
    deadline = time.monotonic() + 12
    counts = [scan_drive(drive, deadline) for drive in drives]
    if before != roots()[1]:
        raise ObservationError("source topology changed during the observation")
    uploads = sum(row["upload_directories"] for row in counts)
    unexpected = sum(row["unexpected"] for row in counts)
    return {
        "complete": unexpected == 0,
        "clear": uploads == 0 and unexpected == 0,
        "drives": len(counts),
        "upload_directory_copies": uploads,
        "metadata_file_copies": sum(row["with_metadata"] for row in counts),
        "unexpected_entries": unexpected,
    }


def main():
    try:
        result = inventory()
    except (OSError, ValueError, KeyError, TypeError) as error:
        message = str(error) if isinstance(error, ObservationError) else type(error).__name__
        result = {"complete": False, "clear": False, "error": message}
    print(json.dumps(result))
    return 0 if result["clear"] else 1 if result["complete"] else 2


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Expire only old Graylog pairs covered by today's verified off-host copy."""

from datetime import date, datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import quote
from zoneinfo import ZoneInfo


KEEP = 21
LIBEXEC = Path("/usr/local/libexec/homelab-graylog-backup")
AUTH = Path("/etc/graylog-retention")
DISK = Path("/mnt/f39ac8b4-7319-42ec-b12e-dd3d4d98a85f")
OFFHOST = DISK / "proxmox-backup-pilot/asrock-graylog-offhost"
SNAPSHOT = re.compile(r"graylog-scheduled-\d{8}t\d{6}z-[a-f0-9]{6}")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def private(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077,
            f"Expected root-only local data: {path.name}")
    return path


def dates(directory):
    return {date.fromisoformat(item.name).isoformat() for item in directory.iterdir()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", item.name)}


def pair(directory, day):
    checkpoint = private(directory / day, directory=True)
    receipt = json.loads(private(checkpoint / "COMPLETE.json").read_text())
    name = receipt["snapshot"]
    shards = receipt["shards"]
    require(receipt["day"] == day and receipt["state"] == "SUCCESS"
            and receipt["repository"] == "homelab_asrock" and SNAPSHOT.fullmatch(name)
            and shards["failed"] == 0 and shards["successful"] == shards["total"] > 0,
            f"Invalid checkpoint receipt for {day}")
    with private(checkpoint / "graylog-mongo.archive.gz").open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    require(digest == receipt["mongo_archive_sha256"], f"Mongo archive checksum changed for {day}")
    return [name, digest]


def catalog(entries, field, state):
    names = {entry[field]: entry["uuid"] for entry in entries}
    require(len(names) == len(entries) and all(entry["state"] == state for entry in entries),
            "Unexpected or incomplete OpenSearch catalog")
    return names


def provide_proof(day):
    require(os.environ.get("SSH_ORIGINAL_COMMAND") == "retention-proof", "Unknown retention proof request")
    subprocess.run([LIBEXEC / "graylog-offhost-backup", "check", day],
                   check=True, stdout=subprocess.DEVNULL, timeout=360)
    checkpoint = private(OFFHOST / f"checkpoint-{day}", directory=True)
    repository = checkpoint / "repository"
    pointer = (repository / "index.latest").read_bytes()
    generation = int.from_bytes(pointer, "big", signed=True)
    require(len(pointer) == 8 and generation >= 0, "Invalid off-host catalog pointer")
    snapshots = catalog(json.loads((repository / f"index-{generation}").read_bytes())["snapshots"], "name", 1)
    paired = checkpoint / "paired"
    pairs = {date_name: pair(paired, date_name) for date_name in sorted(dates(paired))}
    require(day in pairs and all(value[0] in snapshots for value in pairs.values()),
            "Published off-host snapshot pairs are incomplete")
    return {"day": day, "pairs": pairs, "snapshots": snapshots}


def fetch_proof(day):
    transport = [
        "/usr/bin/ssh", "-F", "/dev/null", "-T", "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
        "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", f"UserKnownHostsFile={AUTH / 'known_hosts'}", "-o", "HostName=192.168.7.139",
        "-o", "HostKeyAlias=proxmox-graylog-retention", "-i", str(AUTH / "id_ed25519"),
        "root@proxmox-graylog-retention", "retention-proof",
    ]
    proof = json.loads(subprocess.check_output(transport, stdin=subprocess.DEVNULL, timeout=400))
    require(proof["day"] == day and day == max(proof["pairs"]), "Off-host proof is not for today's capture")
    require(all(SNAPSHOT.fullmatch(item[0]) and item[0] in proof["snapshots"]
                for item in proof["pairs"].values()), "Invalid off-host snapshot pairs")
    require(len({item[0] for item in proof["pairs"].values()}) == len(proof["pairs"]),
            "Repeated snapshot identities in the off-host proof")
    return proof


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def expire(capture, proof, apply):
    paired = capture.STATE
    pending = capture.VOLUME / ".retention-pending"
    with private(paired / "capture.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        node, _ = capture.verify_storage()
        app = capture.app_client()
        capture.require_healthy(app)

        active = dates(paired)
        retired = dates(private(pending, directory=True)) if pending.exists() or pending.is_symlink() else set()
        pairs = proof["pairs"]
        ordered = sorted(pairs)
        retained = set(ordered[-KEEP:])
        eligible = ordered[:-KEEP]
        require(retained <= active and not active & retired and (active | retired) <= pairs.keys(),
                "Local paired checkpoints disagree with the off-host proof")
        for day in sorted(active | retired):
            require(pair(paired if day in active else pending, day) == pairs[day],
                    f"Local checkpoint differs from off-host proof for {day}")
        require(retired <= set(eligible), "A retained checkpoint is in the retention staging directory")

        expected = proof["snapshots"]
        allowed_missing = {pairs[day][0] for day in eligible}
        with TemporaryDirectory(prefix="graylog-retention.", dir="/run") as workspace, \
                capture.snapshot_client(app, node, Path(workspace)) as call:
            endpoint = "/_snapshot/" + capture.REPOSITORY
            registered = capture.request(call, "GET", endpoint)[capture.REPOSITORY]
            require(registered["type"] == "fs" and registered["settings"]["location"] == capture.REPOSITORY_BIND,
                    "Registered repository does not match the protected volume")
            require(not capture.request(call, "GET", endpoint + "/_current")["snapshots"],
                    "A Graylog snapshot operation is active")

            def live_catalog():
                rows = capture.request(call, "GET", endpoint + "/_all")["snapshots"]
                return catalog(rows, "snapshot", "SUCCESS")

            current = live_catalog()
            require(all(expected.get(name) == native_uuid for name, native_uuid in current.items())
                    and expected.keys() - current.keys() <= allowed_missing,
                    "The live OpenSearch catalog differs from the off-host proof")
            require({pairs[day][0] for day in eligible if day not in active | retired}.isdisjoint(current),
                    "An expired checkpoint directory is missing while its snapshot remains")
            if not apply:
                return {"eligible_days": [day for day in eligible if day in active | retired],
                        "retained_days": len(retained), "preserved_unpaired": len(expected) - len(pairs)}

            if set(eligible) & (active | retired):
                pending.mkdir(mode=0o700, exist_ok=True)
                private(pending, directory=True)
            expired = []
            for day in eligible:
                if day not in active | retired:
                    continue
                name = pairs[day][0]
                isolated = pending / day
                if day in active:
                    source = private(paired / day, directory=True)
                    require(not isolated.exists() and not isolated.is_symlink(),
                            f"Unexpected staged checkpoint for {day}")
                    source.rename(isolated)
                    sync_directory(paired)
                    sync_directory(pending)
                if name in current:
                    status, body = call("DELETE", endpoint + "/" + quote(name, safe=""))
                    if status in {400, 401, 403} and live_catalog() == current:
                        isolated.rename(paired / day)
                        sync_directory(paired)
                        sync_directory(pending)
                    require(status == 200 and json.loads(body).get("acknowledged"),
                            f"OpenSearch did not acknowledge expiry for {day}")
                    del current[name]
                    require(live_catalog() == current, "Snapshot identities changed during retention")
                # A crash during file cleanup can leave only scratch, not an active pair.
                with TemporaryDirectory(prefix=f".cleanup-{day}.", dir=pending) as cleanup:
                    private(isolated, directory=True).rename(Path(cleanup) / "pair")
                    sync_directory(pending)
                sync_directory(pending)
                expired.append(day)
            require(live_catalog() == current, "Snapshot identities changed after expiry")
    capture.require_healthy(app)
    return {"expired_days": expired, "retained_days": len(retained),
            "preserved_unpaired": len(expected) - len(pairs)}


def main():
    mode, = sys.argv[1:]
    day = datetime.now(ZoneInfo("America/Chicago")).date().isoformat()
    if mode == "proof":
        return provide_proof(day)
    require(mode in {"plan", "expire"}, "Usage: graylog-local-retention.py {plan|expire|proof}")
    if mode == "expire":
        enabled_since = private(AUTH / "enabled-since").read_text().strip()
        require(date.fromisoformat(enabled_since).isoformat() == enabled_since <= day,
                "Retention is awaiting the first verified scheduled copy")
    helper = LIBEXEC / "capture.py"
    with helper.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest()
                == "2541c449c429a94d08bb0796ea1b30c05b4b05b5f65649b9d630bf3e6d4cfe2a",
                "Native Graylog capture helper differs from the verified version")
    capture = SimpleNamespace(**runpy.run_path(str(helper)))
    return expire(capture, fetch_proof(day), mode == "expire")


if __name__ == "__main__":
    print(json.dumps(main(), sort_keys=True))

#!/usr/bin/env python3
"""Verify and publish one off-host AppFlowy backup."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from uuid import UUID


CHECKPOINT_FILES = {"checkpoint.json", "references.json", "database.dump", "SHA256SUMS", "objects/manifest.json"}
OBJECT_FILE = re.compile(r"object-[0-9]{6,}\.bin")
SHA256 = re.compile(r"[0-9a-f]{64}")
GIB = 1024**3


class BackupError(Exception):
    """A failure message that does not contain backup payloads or credentials."""


def accepted_member(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise BackupError("The archive contains a path outside the checkpoint.")
    value = path.as_posix()
    if value not in CHECKPOINT_FILES and (
        path.parent != PurePosixPath("objects") or not OBJECT_FILE.fullmatch(path.name)
    ):
        raise BackupError("The archive contains an unexpected file.")
    return value


def extract_checkpoint(stream, target):
    """Accept only the plain files in the backup schema and reserve disk space."""
    (target / "objects").mkdir(mode=0o700)
    extracted = set()
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            if member.isdir() and PurePosixPath(member.name).as_posix() in {".", "objects"}:
                continue
            if not member.isfile() or member.sparse:
                raise BackupError("The archive contains a non-regular file.")
            name = accepted_member(member.name)
            if name in extracted:
                raise BackupError("The archive contains a duplicate file.")
            if member.size < 0 or shutil.disk_usage(target).free < member.size + GIB:
                raise BackupError("The off-host store lacks space for the checkpoint and a free-space reserve.")
            with archive.extractfile(member) as source, (target / name).open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            extracted.add(name)
    if not CHECKPOINT_FILES <= extracted:
        raise BackupError("The archive is missing checkpoint files.")
    return extracted


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def verified_checksums(root, extracted):
    result = {}
    for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        checksum, sep, filename = line.partition("  ")
        if not sep or not SHA256.fullmatch(checksum):
            raise BackupError("The archive contains an invalid checksum record.")
        name = accepted_member(filename)
        if name == "SHA256SUMS" or name in result or name not in extracted:
            raise BackupError("The checksum manifest contains an unexpected entry.")
        with (root / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != checksum:
                raise BackupError("A received file does not match the archive checksum.")
        result[name] = checksum
    if result.keys() != extracted - {"SHA256SUMS"}:
        raise BackupError("The archive includes files without checksums.")
    return result


def approved_digest(path):
    if path is None:
        return None
    metadata = path.lstat()
    if path.is_symlink() or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise BackupError("The missing-document policy file must be private.")
    value = path.read_text(encoding="utf-8").strip()
    if not SHA256.fullmatch(value):
        raise BackupError("The missing-document policy must contain a SHA-256 digest.")
    return value


def verify_bundle(root, extracted, policy):
    checksums = verified_checksums(root, extracted)
    checkpoint = read_json(root / "checkpoint.json")
    refs = read_json(root / "references.json")
    manifest = read_json(root / "objects/manifest.json")
    if checkpoint["format"] != 1 or checkpoint["captured_at"] != refs["captured_at"]:
        raise BackupError("The checkpoint and database references disagree.")
    captured = datetime.fromisoformat(checkpoint["captured_at"])
    if captured.utcoffset() is None:
        raise BackupError("The checkpoint timestamp has no time zone.")

    objects = {}
    filenames = set()
    attachments = {}
    for row in manifest:
        if not OBJECT_FILE.fullmatch(row["file"]):
            raise BackupError("The object manifest uses an invalid payload name.")
        name = "objects/" + row["file"]
        key = row["key"]
        if name in filenames or key in objects or checksums.get(name) != row["sha256"]:
            raise BackupError("An object lacks a unique checksummed payload.")
        if (root / name).stat().st_size != row["bytes"]:
            raise BackupError("An object payload has the wrong size.")
        filenames.add(name)
        objects[key] = row
        if "attachment" in row["kinds"]:
            parts = PurePosixPath(key).parts
            if len(parts) not in (2, 3):
                raise BackupError("An attachment has an invalid object key.")
            identity = (parts[0], "_".join(parts[1:]))
            if identity in attachments:
                raise BackupError("An attachment has more than one payload.")
            attachments[identity] = row

    if filenames != extracted - CHECKPOINT_FILES:
        raise BackupError("An object file is absent from the object manifest.")

    claimed = set()
    missing = []
    for workspace, oid in refs["collabs"]:
        key = f"collabs/{UUID(workspace)}/{UUID(oid)}/encoded_collab.v1.zstd"
        row = objects.get(key)
        if row and "collab" in row["kinds"]:
            claimed.add(key)
            subprocess.run(
                ["zstd", "-qt", "--", str(root / "objects" / row["file"])],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=True, timeout=30,
            )
        elif UUID(workspace) == UUID(oid):
            raise BackupError("A workspace folder payload is missing.")
        else:
            missing.append(key)
    if missing:
        digest = hashlib.sha256(("\n".join(sorted(missing)) + "\n").encode()).hexdigest()
        if len(missing) != 3 or digest != policy:
            raise BackupError("The checkpoint is missing unexpected document bodies.")
    if sorted(missing) != checkpoint["approved_missing_collabs"]:
        raise BackupError("The approved omission record does not match the archived references.")

    for workspace, file_id, size in refs["attachments"]:
        row = attachments.get((workspace, file_id))
        if not row or row["bytes"] != size:
            raise BackupError("An attachment reference has no matching payload.")
        claimed.add(row["key"])
    for _, key in refs["published"]:
        if key not in objects or "published" not in objects[key]["kinds"]:
            raise BackupError("A publication reference has no matching payload.")
        claimed.add(key)

    if (
        claimed != objects.keys()
        or checkpoint["objects"] != len(manifest)
        or checkpoint["object_bytes"] != sum(row["bytes"] for row in manifest)
        or (root / "database.dump").stat().st_size == 0
    ):
        raise BackupError("The checkpoint file inventory does not match the database references.")
    return captured, len(manifest), len(missing)


def checked_store(store, mount, mount_uuid):
    if not store.is_absolute() or not mount.is_absolute() or store.parent != mount:
        raise BackupError("The off-host store must be a direct child of the configured backup mount.")
    attached = subprocess.check_output(
        ["findmnt", "-n", "-o", "UUID,FSTYPE", "--mountpoint", str(mount)], text=True, timeout=10
    ).split()
    if attached != [mount_uuid, "ext4"]:
        raise BackupError("The expected off-host backup disk is not mounted.")
    store.mkdir(mode=0o700, exist_ok=True)
    meta = store.lstat()
    if (
        store.is_symlink() or not store.is_dir() or meta.st_dev != mount.stat().st_dev
        or meta.st_uid != os.geteuid() or meta.st_mode & 0o077
    ):
        raise BackupError("The off-host checkpoint store must be private and on the backup disk.")


def prepare(stream, stage, policy):
    directory = stage / "checkpoint"
    directory.mkdir(mode=0o700)
    extracted = extract_checkpoint(stream, directory)
    return verify_bundle(directory, extracted, policy)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mount", type=Path, required=True)
    parser.add_argument("--mount-uuid", required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--approved-missing-file", type=Path)
    parser.add_argument("--ssh-config", type=Path)
    parser.add_argument("--source")
    args = parser.parse_args()
    os.umask(0o077)

    def verify_mount():
        checked_store(args.store, args.mount, args.mount_uuid)

    try:
        if bool(args.ssh_config) != bool(args.source):
            raise BackupError("Provide both the SSH configuration and source, or stream a checkpoint on stdin.")
        if args.source and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", args.source):
            raise BackupError("The configured SSH host alias is invalid.")
        policy = approved_digest(args.approved_missing_file)
        verify_mount()
        with tempfile.TemporaryDirectory(prefix=".incoming-", dir=args.store) as path:
            stage = Path(path)
            if args.source:
                with subprocess.Popen(
                    [
                        "ssh", "-F", str(args.ssh_config), "-T", "-n", "-o", "BatchMode=yes",
                        "-o", "StrictHostKeyChecking=yes", args.source, "appflowy-checkpoint",
                    ],
                    stdout=subprocess.PIPE,
                ) as source:
                    try:
                        captured, count, missing = prepare(source.stdout, stage, policy)
                        # Drain padding before waiting, and require the sender's success.
                        while source.stdout.read(64 * 1024):
                            pass
                        if source.wait(timeout=15) != 0:
                            raise BackupError("The AppFlowy source reported an incomplete capture.")
                    finally:
                        if source.poll() is None:
                            source.terminate()
                            try:
                                source.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                source.kill()
            else:
                captured, count, missing = prepare(sys.stdin.buffer, stage, policy)
            if args.source:
                age = datetime.now(timezone.utc) - captured
                if age < -timedelta(seconds=30) or age > timedelta(hours=1):
                    raise BackupError("The AppFlowy sender returned a checkpoint outside the current backup window.")
            temporary = stage / "checkpoint"
            for file in temporary.rglob("*"):
                if file.is_file():
                    with file.open("rb") as payload:
                        os.fsync(payload.fileno())
            sync_directory(temporary / "objects")
            sync_directory(temporary)
            stamp = captured.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            generation = args.store / f"checkpoint-{stamp}-{stage.name.rsplit('-', 1)[1]}"
            verify_mount()
            temporary.rename(generation)
            sync_directory(args.store)
            print(f"Verified AppFlowy backup {generation.name}: {count} objects, {missing} approved absences.")
        return 0
    except BackupError as error:
        print(error, file=sys.stderr)
    except Exception as error:  # Do not print exception contents containing backup data.
        print(f"AppFlowy backup verification failed: {type(error).__name__}.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

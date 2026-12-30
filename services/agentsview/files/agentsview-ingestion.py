#!/usr/bin/python3
"""Compare recent NAS Codex receipts to the live read-only SQLite index."""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

STATE = Path("/var/lib/agentsview-ingestion/pending.json")
LIMIT = 900
HASH_READ_LIMIT = 8 * 2**20


def mirror_matches(source, source_root, size, mtime, digest):
    try:
        resolved = source.resolve(strict=True)
        if not resolved.is_relative_to(source_root):
            return False
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        with os.fdopen(os.open(resolved, flags), "rb") as handle:
            before = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode):
                return False
            if (before.st_size, before.st_mtime_ns // 10**9) != (size, mtime):
                return False
            contents = handle.read(size + 1)
            after = source.stat()
    except (OSError, RuntimeError):
        return False
    return (len(contents) == size and os.path.samestat(before, after)
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns
            and hashlib.sha256(contents).hexdigest() == digest)


def check(db, receipts, previous, source_root=Path("/sources")):
    pending = {}
    remaining_hash_bytes = HASH_READ_LIMIT
    cutoff = time.time() - LIMIT
    for path in previous.keys() | receipts.keys():
        row = db.execute(
            "SELECT file_size, file_mtime, file_hash FROM sessions "
            "WHERE agent='codex' AND file_path=? AND deleted_at IS NULL",
            ("/sources/" + path,),
        ).fetchone()
        current = receipts.get(path)
        if current and row and (row[0], row[1] // 10**9) == tuple(current[1:]):
            continue
        # The mirror can restore an older timestamp on an already indexed file.
        # For overdue receipts, compare its bytes before raising an alert.
        if current and row and row[2]:
            received, size, mtime = current
            if (received <= cutoff and row[0] == size and row[1] // 10**9 > mtime
                    and 0 <= size < remaining_hash_bytes):
                remaining_hash_bytes -= size + 1
                if mirror_matches(source_root / path, source_root, size, mtime, row[2]):
                    continue
        # Keep the oldest outstanding append until the index passes it.
        # Frequent uploads must not continually reset the grace period.
        old = previous.get(path)
        if old and (not row or row[0] < old[1] or row[1] // 10**9 < old[2]):
            pending[path] = old
        elif current:
            pending[path] = current
    return pending


def main():
    receipts = json.loads(subprocess.check_output([
        "ssh", "-F", "/dev/null", "-i", "/etc/agentsview/mirror/id_ed25519",
        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=15",
        "-o", "UserKnownHostsFile=/etc/agentsview/mirror/known_hosts",
        sys.argv[1], "codex-receipts",
    ], timeout=60))
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    db = sqlite3.connect("file:/data/sessions.db?mode=ro", uri=True, timeout=5)
    try:
        pending = check(db, receipts, previous)
    finally:
        db.close()
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(pending))
    tmp.replace(STATE)
    now = time.time()
    late = [p for p, item in pending.items() if now - item[0] >= LIMIT]
    missing = sum(not (Path("/sources") / p).is_file() for p in late)
    oldest = max((int(now - v[0]) for v in pending.values()), default=0)
    print(f"receipts={len(receipts)} pending={len(pending)} oldest_s={oldest} "
          f"overdue={len(late)} absent_from_mirror={missing}", flush=True)
    # Atomic rsync needs room for a complete replacement plus ongoing growth.
    free = shutil.disk_usage("/sources").free
    reserve = max(30 * 2**30, 2 * max((v[1] for v in receipts.values()), default=0))
    if free < reserve:
        sys.exit(f"Low mirror space: available={free} reserve={reserve}")
    if late:
        sys.exit("Codex indexing overdue: " + ", ".join(p[-42:-6] for p in late[:3]))


if __name__ == "__main__":
    main()

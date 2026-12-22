#!/usr/bin/env python3
"""Extract only Pi-hole policy data from a v6 Teleporter ZIP."""
import argparse
import io
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

GRAVITY_PATH = "etc/pihole/gravity.db"
MAX_MEMBER_SIZE = 256 * 1024 * 1024

def prepare(source: Path, destination: Path) -> None:
    with ZipFile(source) as backup:
        entries = [entry for entry in backup.infolist() if entry.filename == GRAVITY_PATH]
        if len(entries) != 1 or not 0 < entries[0].file_size <= MAX_MEMBER_SIZE:
            raise ValueError("Expected one nonempty Pi-hole v6 gravity database")
        gravity = backup.read(entries[0])
    if not gravity.startswith(b"SQLite format 3\x00"):
        raise ValueError("Teleporter gravity data is not a SQLite database")
    payload = io.BytesIO()
    with ZipFile(payload, "w", compression=ZIP_DEFLATED) as filtered:
        filtered.writestr(GRAVITY_PATH, gravity)
    old_mask = os.umask(0o077)
    try:
        with destination.open("xb") as output:
            output.write(payload.getbuffer())
    finally:
        os.umask(old_mask)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.destination)

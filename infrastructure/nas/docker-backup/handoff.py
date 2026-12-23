"""Identify the read-only Btrfs snapshots taken by one Hyper Backup worker."""
from datetime import datetime
import os
from pathlib import Path
import re

ROOT = Path("/volume1/@sharesnap")
SHARES = ("docker", "recordings")
STAMP = r"(?P<when>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))"
PREFIX = STAMP + r" \S+ img_backup\[(?P<pid>\d+)\]: .*"
START = re.compile(PREFIX + r"Cloud Backup Task has been started: task_ID: 14\s*")
CAPTURE = re.compile(
    PREFIX + r"take share \[(?P<share>docker|recordings)\] backup snapshot "
    r"\[(?P<path>/volume1/@sharesnap/(?:docker|recordings)/GMT[+-]\d{2}(?::?\d{2})?-"
    r"\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2})\]\s*"
)


class LogTail:
    """Read only records appended after opening the log, including after rotation."""

    def __init__(self, path):
        self.path = path
        self.handle = self.path.open("rb")
        self.handle.seek(0, os.SEEK_END)
        self.partial = b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.handle.close()

    def read(self):
        chunk = self.handle.read(262144)
        if not chunk:
            try:
                current = self.path.stat()
            except FileNotFoundError:
                return []
            previous = os.fstat(self.handle.fileno())
            if (previous.st_dev, previous.st_ino) != (current.st_dev, current.st_ino):
                # A complete record still on the old inode takes precedence.
                chunk = self.handle.read(262144)
                if not chunk:
                    self.handle.close()
                    self.handle = self.path.open("rb")
                    self.partial = b""
                    chunk = self.handle.read(262144)
            elif current.st_size < self.handle.tell():
                self.handle.seek(0)
                self.partial = b""
                chunk = self.handle.read(262144)
        lines = (self.partial + chunk).split(b"\n")
        self.partial = lines.pop()
        if len(self.partial) > 262144:
            raise RuntimeError("Overlong Hyper Backup log entry")
        return [line.decode(errors="replace") for line in lines]


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class Handoff:
    def __init__(self, pid, launched, expected_parents):
        self.pid = str(pid)
        self.launched = launched.replace(microsecond=0)
        self.parents = expected_parents
        self.started = None
        self.captures = {}

    def receive(self, lines, now):
        for line in lines:
            start = START.fullmatch(line)
            if start and start["pid"] == self.pid:
                when = parse_time(start["when"])
                if self.launched <= when <= now:
                    if self.started is not None and self.started != when:
                        raise RuntimeError("Multiple starts for the selected Task 14 worker")
                    self.started = when
                continue
            event = CAPTURE.fullmatch(line)
            if self.started is None or not event or event["pid"] != self.pid:
                continue
            when = parse_time(event["when"])
            if not self.started <= when <= now:
                continue
            share = event["share"]
            path = Path(event["path"])
            if path.parent != ROOT / share:
                continue
            if share in self.captures and self.captures[share][0] != path:
                raise RuntimeError("Multiple snapshot paths for one Task 14 share")
            self.captures[share] = path, when

    def verify(self, inspect):
        if set(self.captures) != set(SHARES):
            return None
        result = {}
        for share, (path, logged) in self.captures.items():
            meta, readonly = inspect(path)
            created = datetime.strptime(meta["Creation time"], "%Y-%m-%d %H:%M:%S %z")
            if (not readonly or meta["Parent UUID"] != self.parents[share]
                    or meta["UUID"] == self.parents[share] or not self.launched <= created <= logged):
                raise RuntimeError("Invalid Task 14 snapshot metadata for " + share)
            result[share] = {"path": str(path), "uuid": meta["UUID"], "created": created.isoformat()}
        return result

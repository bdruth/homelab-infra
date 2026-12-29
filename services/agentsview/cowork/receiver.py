#!/usr/bin/python3
"""Chrome native messaging host. Only complete transcripts enter the mirror."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone

ROOT = Path("/var/lib/agentsview-cowork")
ORIGIN = "chrome-extension://gbfoiodnjfncmenomapoahimagbhjkbj/"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="wb") as out:
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def stamp(value):
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not parsed.tzinfo:
        raise ValueError("no timezone")
    return parsed.astimezone(timezone.utc)


class Receiver:
    def __init__(self, root):
        self.root = root
        self.status = root / "status.json"
        self.org = None
        self.session = None
        self.previous = 0
        if self.status.exists():
            self.previous = json.loads(self.status.read_bytes())["last_success"]

    def record(self, state, checked=0, changed=0, errors=0, limited=False, listed=0):
        if state not in {"ok", "incomplete", "scope_required", "auth_required",
                         "running", "error", "rate_limited"}:
            raise ValueError("unknown status")
        now = int(time.time())
        if state in {"ok", "incomplete"} and not errors:
            self.previous = now
        save(self.status, encode(dict(state=state, listed=int(listed), checked=int(checked), changed=int(changed),
                                      errors=int(errors), limited=bool(limited),
                                      updated_at=now, last_success=self.previous)))

    def receive(self, op, **args):
        if op == "start":
            self.record("running")
        elif op == "status":
            self.record(**args)
        elif op == "pin":
            path = self.root / "organization"
            org = str(uuid.UUID(args["org"]))
            if not path.exists():
                save(path, (org + "\n").encode())
            self.org = org if org == path.read_text().strip() else None
            return {"match": bool(self.org)}
        elif self.org is None:
            raise ValueError("no organization")
        elif op == "begin":
            self.session = Session(self.root, self.org, **args)
            return {"skip": self.session.fresh()}
        elif op == "turns":
            for turn in args["turns"]:
                self.session.add(**turn)
        elif op == "finish":
            result = self.session.publish()
            self.session = None
            return {"changed": result}
        else:
            raise ValueError("unknown command")
        return {}


class Session:
    def __init__(self, root, org, id, title, created, updated, lastEvent=None):
        if not re.fullmatch(r"cse_[a-zA-Z0-9_-]{1,128}", id) or not isinstance(title, str):
            raise ValueError("invalid session")
        self.uid = str(uuid.uuid5(uuid.UUID(org), id))
        name = "local_" + self.uid
        workspace = root / "sessions" / "cloud" / "personal"
        self.transcript = workspace / name / ".claude" / "projects" / "cloud" / (self.uid + ".jsonl")
        self.metadata = workspace / (name + ".json")
        self.marker = root / "markers" / self.uid
        self.created = stamp(created)
        self.updated = max(stamp(updated), stamp(lastEvent or updated))
        self.meta = encode(dict(sessionId=name, cliSessionId=self.uid, title=title,
                                createdAt=int(self.created.timestamp() * 1000),
                                lastActivityAt=int(self.updated.timestamp() * 1000)))
        self.fingerprint = hashlib.sha256(self.meta + encode([updated, lastEvent])).digest()
        self.rows = {}
        self.parent = None

    def fresh(self):
        # Re-read recent sessions even with unchanged timestamps to repair partial replies.
        return (time.time() - self.updated.timestamp() > 3600 and
                self.transcript.exists() and self.metadata.exists() and
                self.marker.exists() and self.marker.read_bytes() == self.fingerprint)

    def add(self, id, role, text, timestamp=None, model=None):
        if not isinstance(id, str) or not id or role not in ("user", "assistant"):
            raise ValueError("invalid event")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("invalid content")
        event = str(uuid.uuid5(uuid.UUID(self.uid), id))
        if event in self.rows:
            return
        message = {"role": role, "content": text}
        if role == "assistant" and isinstance(model, str) and model:
            message["model"] = model
        when = stamp(timestamp) if timestamp else self.created
        self.rows[event] = encode(dict(type=role, message=message, uuid=event,
                                       parentUuid=self.parent, sessionId=self.uid,
                                       timestamp=when.isoformat()))
        self.parent = event

    def publish(self):
        if not self.rows:
            if self.transcript.exists():
                raise ValueError("empty existing session")
            return False
        body = b"".join(self.rows.values())
        changed = False
        for path, content in ((self.transcript, body), (self.metadata, self.meta)):
            if not path.exists() or path.read_bytes() != content:
                save(path, content)
                changed = True
        save(self.marker, self.fingerprint)
        return changed


def serve(reader, writer, receiver):
    while header := reader.read(4):
        size, = struct.unpack("=I", header)
        if size > 32 * 1024 * 1024:
            return
        try:
            request = json.loads(reader.read(size))
            reply = encode({"ok": True, **receiver.receive(**request)})
        except (ValueError, OSError, TypeError, KeyError, AttributeError, OverflowError):
            reply = encode({"ok": False})
        writer.write(struct.pack("=I", len(reply)) + reply)
        writer.flush()


if __name__ == "__main__":
    if sys.argv[1:2] != [ORIGIN]:
        sys.exit(1)
    os.umask(0o077)
    serve(sys.stdin.buffer, sys.stdout.buffer, Receiver(ROOT))

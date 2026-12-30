import base64
import hashlib
import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from receiver import ORIGIN, Receiver, serve

ORG = "00000000-0000-4000-9000-000000000001"
SESSION = dict(id="cse_123", title="Example", created="2026-05-01T12:00:00Z",
               updated="2026-05-01T12:05:05Z")
PROMPT = dict(id="event1", role="user", text="Sample message")
REPLY = dict(id="event2", role="assistant", text="Hello", model="claude-sonnet-4")
DATA = [{"op": "start"}, {"op": "pin", "org": ORG}, {"op": "begin", **SESSION},
        {"op": "turns", "turns": [PROMPT, PROMPT, REPLY]}, {"op": "finish"},
        {"op": "status", "state": "ok", "listed": 3, "checked": 1, "changed": 1}]


def fixture(root):
    buf = io.BytesIO()
    out = io.BytesIO()
    for command in DATA:
        payload = json.dumps(command).encode()
        buf.write(struct.pack("=I", len(payload)) + payload)
    buf.seek(0)
    serve(buf, out, Receiver(root))
    out.seek(0)
    while header := out.read(4):
        size, = struct.unpack("=I", header)
        if not json.loads(out.read(size))["ok"]:
            raise AssertionError("unexpected error")


class TestReceiver(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        fixture(self.root)

    def test_manifest_identity(self):
        manifest = Path(__file__).parent / "extension/manifest.json"
        key = base64.b64decode(json.loads(manifest.read_text())["key"])
        prefix = hashlib.sha256(key).hexdigest()[:32]
        ext = prefix.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
        self.assertEqual(ORIGIN, f"chrome-extension://{ext}/")

    def test_layout_and_dedup(self):
        meta, = (self.root / "sessions/cloud/personal").glob("local_*.json")
        uid = json.loads(meta.read_text())["cliSessionId"]
        transcript = meta.with_suffix("") / ".claude/projects/cloud" / (uid + ".jsonl")
        first, second = map(json.loads, transcript.read_text().splitlines())
        self.assertEqual(first["uuid"], second["parentUuid"])
        self.assertEqual(second["sessionId"], uid)
        self.assertEqual(transcript.stat().st_mode & 0o777, 0o600)
        stamp = transcript.stat().st_mtime_ns
        fixture(self.root)
        self.assertEqual(transcript.stat().st_mtime_ns, stamp)

    @unittest.skipUnless(os.environ.get("AGENTSVIEW_TEST_BINARY"), "optional offline AgentsView check")
    def test_real_import(self):
        data = self.root / "data"
        data.mkdir(mode=0o700)
        (data / "config.toml").write_text(
            '[[session_sources]]\nagent = "cowork"\n'
            f'dir = "{self.root}/sessions"\n'
            'machine = "c9ee1cc9d7fb4073a6472f20b5efbe70"\n')
        binary = str(Path(os.environ["AGENTSVIEW_TEST_BINARY"]).resolve())
        env = {"HOME": str(self.root), "AGENTSVIEW_NO_DAEMON": "1",
               "AGENTSVIEW_DATA_DIR": str(data), "AGENTSVIEW_TELEMETRY_ENABLED": "0"}
        for _ in range(2):
            subprocess.run([binary, "source", "sync"], env=env, cwd=self.root, timeout=30,
                           capture_output=True, check=True)
        db = sqlite3.connect(data / "sessions.db")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT agent, message_count FROM sessions").fetchall(),
                         [("cowork", 2)])
        self.assertEqual(db.execute("SELECT role, content FROM messages ORDER BY id").fetchall(),
                         [("user", PROMPT["text"]), ("assistant", REPLY["text"])])

    def test_limits_and_recovery(self):
        r = Receiver(self.root)
        self.assertEqual(json.loads(r.status.read_bytes())["listed"], 3)
        previous = r.previous
        self.assertFalse(r.receive("pin", org=str(uuid.uuid4()))["match"])
        with self.assertRaises(ValueError):
            r.receive("begin", **SESSION)
        r.receive("pin", org=ORG)
        self.assertTrue(r.receive("begin", **SESSION)["skip"])
        self.assertFalse(r.receive("begin", **dict(SESSION, title="Changed"))["skip"])
        with self.assertRaises(ValueError):
            r.receive("finish")
        with self.assertRaises(ValueError):
            r.receive("begin", **dict(SESSION, id="../../x"))
        with patch("receiver.time.time", return_value=previous + 60):
            r.receive("status", state="auth_required")
        self.assertEqual(json.loads(r.status.read_bytes())["last_success"], previous)
        self.assertNotIn("Sample", r.status.read_text())


if __name__ == "__main__":
    unittest.main()

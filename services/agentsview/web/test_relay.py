"""Run with Python 3 on a disposable, empty archive using v0.52.0."""
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import relay
import sync

ID = "22222222-2222-4222-8222-222222222222"
ORG = "11111111-1111-4111-8111-111111111111"
NOW = "2026-03-01T10:05:00Z"


def simulate(path):
    if path == "/api/organizations":
        return [{"uuid": org, "capabilities": ["chat"]} for org in (ORG, ID)]
    if path.startswith("/api/organizations/" + ORG + "/chat_conversations_v2"):
        return {"has_more": False, "data": [{"uuid": ID, "updated_at": NOW, "current_leaf_message_uuid": "b"}]}
    if path.startswith("/api/organizations/" + ORG + "/chat_conversations/"):
        return {"uuid": ID, "name": "test", "created_at": NOW, "updated_at": NOW,
                "current_leaf_message_uuid": "b", "chat_messages": [
                    {"uuid": k, "sender": role, "text": "sample", "created_at": NOW,
                     "parent_message_uuid": parent, "content": [{"type": "text", "text": "sample"}]}
                    for k, role, parent in (("a", "human", "00000000-0000-4000-8000-000000000000"),
                                            ("b", "assistant", "a"))]}
    if path.startswith("/backend-api/conversations?"):
        items = [] if path.endswith("true") else [{"id": ID, "update_time": 1700000000}]
        return {"items": items, "total": len(items), "limit": 50, "offset": 0}
    if path == "/backend-api/conversation/" + ID:
        return {"conversation_id": ID, "title": "sample", "current_node": "b",
                "create_time": 1700000000, "update_time": 1700000000,
                "mapping": {k: {"id": k, "parent": parent, "message": {"id": k,
                            "author": {"role": role}, "create_time": 1700000000,
                            "content": {"content_type": "text", "parts": ["sample"]}}}
                            for k, role, parent in (("a", "user", None), ("b", "assistant", "a"))}}
    raise AssertionError(path)


def serve(root):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.connect(str(root / "chrome/host.sock"))
        client, server = socket.socketpair()
        with client, server, server.makefile("rb") as src, server.makefile("wb") as dst:
            def forward():
                try:
                    relay.relay(conn, src, dst, root / "pin")
                except EOFError:
                    pass
                finally:
                    server.shutdown(socket.SHUT_RDWR)

            t = threading.Thread(target=forward, daemon=True)
            t.start()
            with client.makefile("rb") as request, client.makefile("wb") as answer:
                while True:
                    try:
                        obj = relay.receive(request)
                    except EOFError:
                        return
                    relay.send(answer, dict(version=2, id=obj["id"], status=200,
                                            body=json.dumps(simulate(obj["path"]))))


class Tests(unittest.TestCase):
    def test_notify_once_and_recover(self):
        with tempfile.TemporaryDirectory() as base, patch.object(sync, "STATE", Path(base)), \
                patch.object(sync, "notify") as alert:
            for now in (0, 1800, 7200, 9000):
                sync.record("chatgpt", "sign in", now)
            alert.assert_called_once()
            sync.record("chatgpt", "ok", 10800)
            self.assertEqual(alert.call_count, 2)
            sync.record("chatgpt", "sign in", 12600)
            self.assertEqual(alert.call_count, 2)
            sync.record("chatgpt", "sign in", 14400)
            self.assertEqual(alert.call_count, 3)

    def test_filter(self):
        with tempfile.TemporaryDirectory() as base:
            pin = Path(base) / "pin"
            pin.write_text(ORG)
            reply = {"status": 200, "body": json.dumps(simulate("/api/organizations"))}
            relay.personal_only(reply, pin)
            self.assertEqual([o["uuid"] for o in json.loads(reply["body"])], [ORG])

    def test_index_retry(self):
        with tempfile.TemporaryDirectory() as base, sqlite3.connect(":memory:") as db, \
                patch.object(sync, "OPENWEBUI", Path(base)), patch.object(sync, "COWORK", Path(base) / "cc"):
            sync.COWORK.mkdir()
            db.execute("create table sessions(file_path, file_size, file_mtime, deleted_at)")
            path = Path(base) / "test.jsonl"
            path.write_bytes(b"{}")
            now = time.time()
            self.assertEqual(list(sync.missing_files(db, now)), [])
            self.assertEqual(list(sync.missing_files(db, now + 950)), [path])
            db.execute("insert into sessions values(?,2,?,null)", (str(path), path.stat().st_mtime_ns))
            self.assertEqual(list(sync.missing_files(db, now + 950)), [])
            db.execute("update sessions set file_size=1, deleted_at=1")
            self.assertEqual(list(sync.missing_files(db, now + 950)), [])

    def test_safety(self):
        reply = {"status": 200, "body": "[]"}
        relay.personal_only(reply, Path("/nonexistent"))
        self.assertEqual(reply["status"], 403)
        self.assertEqual(sync.consume([b"event: error", b'data: {"code":"browser_sync_auth_required"}']), "sign in")
        self.assertEqual(sync.consume([]), "interrupted")

    @unittest.skipUnless(os.getenv("TEST_AGENTSVIEW"), "requires AgentsView")
    def test_import(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as base:
            root = Path(base)
            sync.API = "http://127.0.0.1:19841/api/v1/"
            sync.TOKEN = root / "token"
            sync.TOKEN.write_text(os.urandom(32).hex())
            (root / "pin").write_text(ORG)
            env = dict(PATH="/usr/bin:/bin", HOME=base, AGENTSVIEW_DATA_DIR=base,
                       AGENTSVIEW_MODE="serve", AGENTSVIEW_AUTH_TOKEN_FILE=str(sync.TOKEN), AGENTSVIEW_TELEMETRY_ENABLED="0")
            proc = subprocess.Popen([os.environ["TEST_AGENTSVIEW"], "serve", "--no-browser", "--port", "19841",
                                     "--require-auth", "--no-update-check"], env=env)
            try:
                for _ in range(60):
                    if proc.poll() is not None:
                        self.fail("server exited")
                    try:
                        with sync.request("import/claude-ai/chrome", "GET"):
                            break
                    except OSError:
                        time.sleep(.25)
                sync.setup()
                threading.Thread(target=serve, args=(root,), daemon=True).start()
                time.sleep(.3)
                for _ in range(2):
                    for provider in ("claude-ai", "chatgpt"):
                        self.assertEqual(sync.browser(provider), "ok")
                with sqlite3.connect(root / "sessions.db") as db:
                    self.assertEqual(sorted(db.execute("select agent, message_count from sessions")),
                                     [("chatgpt", 2), ("claude-ai", 2)])
            finally:
                proc.terminate()
                proc.wait(timeout=30)


if __name__ == "__main__":
    unittest.main()

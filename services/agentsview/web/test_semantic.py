"""Exercise semantic catch-up with disposable SQLite archives and a fake daemon."""
from contextlib import ExitStack
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import sync

NOW = 1798567200


class SemanticTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(sync, DATABASE=root / "sessions.db",
                                           VECTORS=root / "vectors.db", STATE=root))
        self.archive = sqlite3.connect(sync.DATABASE, isolation_level=None)
        self.addCleanup(self.archive.close)
        self.archive.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY, agent TEXT, project TEXT, "
                             "user_message_count INTEGER, is_automated INTEGER, deleted_at TEXT, created_at TEXT)")
        self.archive.execute("ATTACH DATABASE ? AS vectors", (str(sync.VECTORS),))
        self.archive.executescript("""
            CREATE TABLE vectors.vector_messages(doc_key TEXT, session_id TEXT, content_hash TEXT);
            CREATE TABLE vectors.message_vectors_generations(ordinal INTEGER, state TEXT);
            CREATE TABLE vectors.message_vectors_stamps(ordinal INTEGER, doc_key TEXT, revision TEXT);
            CREATE TABLE vectors.message_vectors_chunks(ordinal INTEGER, doc_key TEXT);
            INSERT INTO vectors.message_vectors_generations VALUES (1, 'retired'), (2, 'active');
        """)
        self.running = False
        self.builds = 0
        self.status = 202
        self.request = stack.enter_context(patch.object(sync, "request", side_effect=self.respond))

    def respond(self, path, method, data=None):
        if (path, method) == ("embeddings/status", "GET"):
            response = BytesIO(json.dumps({"running": self.running}).encode())
            response.status = 200
        else:
            self.assertEqual((path, method), ("embeddings/build", "POST"))
            self.assertEqual(json.loads(data), {"backstop": True})
            self.builds += 1
            if self.status >= 400:
                raise HTTPError(path, self.status, "Build rejected", {}, BytesIO())
            response = BytesIO(b'{}')
            response.status = self.status
        return response

    def add(self, key, agent="chatgpt", project="chatgpt.com", age=86400,
            users=1, automated=0, deleted=None):
        created = datetime.fromtimestamp(NOW - age, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.archive.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (key, agent, project, users, automated, deleted, created))

    def cover(self, key):
        self.archive.execute("INSERT INTO vectors.vector_messages VALUES (?, ?, 'current')", (key, key))
        self.archive.execute("INSERT INTO vectors.message_vectors_stamps VALUES (2, ?, 'current')", (key,))
        self.archive.execute("INSERT INTO vectors.message_vectors_chunks VALUES (2, ?)", (key,))

    def test_mirror_only_and_noncurrent_vectors_are_pending(self):
        for key in ("mirror-only", "retired", "stale", "no-chunk"):
            self.add(key)
            self.archive.execute("INSERT INTO vectors.vector_messages VALUES (?, ?, 'current')", (key, key))
        self.archive.executescript("""
            INSERT INTO vectors.message_vectors_stamps VALUES
                (1, 'retired', 'current'), (2, 'stale', 'old'), (2, 'no-chunk', 'current');
            INSERT INTO vectors.message_vectors_chunks VALUES (1, 'retired'), (2, 'stale');
        """)
        self.assertEqual(sync.check_semantic(NOW), "ok")
        gap = json.loads((sync.STATE / "semantic-gap.json").read_text())
        self.assertEqual(gap["missing"], 4)
        self.assertEqual(self.builds, 1)

    def test_skips_ineligible_and_covered_sessions(self):
        self.add("automated", automated=1)
        self.add("trash", deleted="2026-12-29T12:00:00Z")
        self.add("local", agent="claude", project="local")
        self.add("empty", users=0)
        self.add("covered")
        self.cover("covered")
        self.assertEqual(sync.check_semantic(NOW), "ok")
        self.request.assert_not_called()

    def test_grace_period_uses_import_time(self):
        self.add("recent", age=899)
        self.assertEqual(sync.check_semantic(NOW), "ok")
        self.request.assert_not_called()
        self.assertEqual(sync.check_semantic(NOW + 1), "ok")
        self.assertEqual(self.builds, 1)

    def test_each_web_source_can_trigger_backstop(self):
        for index, (agent, project) in enumerate([("chatgpt", "chatgpt.com"), ("claude-ai", "claude.ai"),
                                                  ("cowork", "cloud"), ("claude", "open_webui")]):
            with self.subTest(agent=agent):
                self.add(agent, agent, project)
                self.assertEqual(sync.check_semantic(NOW + index * 86400), "ok")
                self.assertEqual(self.builds, index + 1)
                self.cover(agent)
                self.assertEqual(sync.check_semantic(NOW + index * 86400 + 1800), "ok")

    def test_running_build_does_not_consume_cooldown(self):
        self.add("historical")
        self.running = True
        self.assertEqual(sync.check_semantic(NOW), "ok")
        self.assertEqual(self.builds, 0)
        self.running = False
        self.assertEqual(sync.check_semantic(NOW + 1800), "ok")
        self.assertEqual(self.builds, 1)

    def test_rejected_requests_do_not_consume_cooldown(self):
        self.add("historical")
        self.status = 409
        self.assertEqual(sync.check_semantic(NOW), "ok")
        self.status = 200
        with self.assertRaisesRegex(ValueError, "unexpected build response"):
            sync.check_semantic(NOW + 60)
        self.status = 503
        with self.assertRaises(HTTPError) as failed:
            sync.check_semantic(NOW + 90)
        self.assertEqual(failed.exception.code, 503)
        self.status = 202
        self.assertEqual(sync.check_semantic(NOW + 120), "ok")
        self.assertEqual(self.builds, 4)

    def test_persistent_gap_reports_lag_before_retrying(self):
        self.add("first")
        self.add("second")
        self.assertEqual(sync.check_semantic(NOW), "ok")
        self.assertEqual(self.builds, 1)
        self.cover("first")
        self.assertEqual(sync.check_semantic(NOW + 1800), "ok")
        self.assertEqual(self.builds, 1)
        self.assertEqual(sync.check_semantic(NOW + 3601), "semantic index behind")
        self.assertEqual(sync.check_semantic(NOW + 6 * 3600 - 1), "semantic index behind")
        self.assertEqual(self.builds, 1)
        self.assertEqual(sync.check_semantic(NOW + 6 * 3600 + 1), "semantic index behind")
        self.assertEqual(self.builds, 2)
        self.cover("second")
        self.assertEqual(sync.check_semantic(NOW + 8 * 3600), "ok")
        self.assertEqual(self.builds, 2)


if __name__ == "__main__":
    unittest.main()

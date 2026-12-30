import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

import collect


class CollectorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.database = self.root / "test.db"
        self.owner = str(uuid.uuid4())
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE user(id, archived_at);
            CREATE TABLE chat(id, user_id, title, current_message_id, chat, meta);
            CREATE TABLE chat_message(id, chat_id, user_id, parent_id, role, content, output, model_id, created_at);
        """)
        self.db.execute("INSERT INTO user VALUES (?,NULL)", (self.owner,))
        self.db.executemany("INSERT INTO chat VALUES (?,?,'title','b',?,NULL)", [
            ("one", self.owner, "{}"), ("other", "not-this-user", "{}"),
            ("temporary", self.owner, '{"temporary":true}'), ("local-1", self.owner, "{}"),
        ])
        self.db.executemany("INSERT INTO chat_message VALUES (?,'one',?,?,?,?,?,'model-name',1735689600)", [
            ("one-a", self.owner, None, "user", '"question"', None),
            ("one-wrong", self.owner, "a", "assistant", '"old branch"', None),
            ("one-b", self.owner, "a", "assistant", '""', json.dumps([
                {"type": "reasoning", "content": [{"type": "output_text", "text": "private"}]},
                {"type": "message", "content": [{"type": "output_text", "text": "reply"}]},
            ])),
        ])
        self.db.commit()

    def export(self):
        self.db.commit()
        return collect.collect(self.database, self.owner, self.root)

    def test_scoped_branch_and_edited_reply(self):
        self.assertEqual(collect.collect(self.database, self.owner)["exported"], 1)
        self.assertFalse((self.root / collect.PROJECT).exists())
        self.assertEqual(self.export()["changed"], 1)
        self.assertEqual(self.export()["changed"], 0)
        [path] = (self.root / collect.PROJECT).glob("*.jsonl")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        a, b, title = map(json.loads, path.read_text().splitlines())
        self.assertEqual(b["parentUuid"], a["uuid"])
        self.assertEqual(b["message"], {"role": "assistant", "model": "model-name", "content": "reply"})
        self.assertEqual(title["customTitle"], "title")
        self.assertEqual(b["sessionId"], path.stem)
        self.assertNotIn("old branch", path.read_text())
        self.db.execute("UPDATE chat_message SET content=? WHERE id='one-b'", ('"short"',))
        self.assertEqual(self.export()["changed"], 1)
        self.assertIn("short", path.read_text())
        self.db.execute("DELETE FROM chat")
        self.export()
        self.assertTrue(path.is_file())

    def test_broken_or_cross_account_branch_preserves_existing(self):
        self.export()
        [path] = (self.root / collect.PROJECT).glob("*.jsonl")
        before = path.read_bytes()
        self.db.execute("UPDATE chat_message SET parent_id='b' WHERE id='one-a'")
        self.assertEqual(self.export()["errors"], 1)
        self.db.execute("UPDATE chat_message SET user_id='other' WHERE id='one-a'")
        self.assertEqual(self.export()["errors"], 1)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            collect.collect(self.database, "missing")

    def test_same_length_edit_updates_mtime_and_preserves_message_ids(self):
        self.export()
        [path] = (self.root / collect.PROJECT).glob("*.jsonl")
        before = path.stat()
        first_id = json.loads(path.read_text().splitlines()[0])["uuid"]
        self.db.execute("UPDATE chat_message SET content=? WHERE id='one-a'", ('"new text"',))
        self.assertEqual(self.export()["changed"], 1)
        self.assertEqual(path.stat().st_size, before.st_size)
        self.assertGreater(int(path.stat().st_mtime), int(before.st_mtime))
        self.assertEqual(json.loads(path.read_text().splitlines()[0])["uuid"], first_id)

    @patch("collect.subprocess.run")
    def test_upload_limited_to_project(self, run):
        collect.upload(self.root, "nobody@nas")
        argv = run.call_args.args[0]
        self.assertEqual(argv[-1], "nobody@nas:claude/projects/")
        self.assertIn("--include=/-open-webui/*.jsonl", argv)
        self.assertIn("--exclude=*", argv)
        self.assertNotIn("--delete", argv)
        self.assertNotIn("--append-verify", argv)

    @patch("collect.notify")
    def test_alert_and_recovery(self, notify):
        state = self.root / "health.json"
        for ok in [True, False, True, False, False]:
            collect.health(state, ok)
        notify.assert_not_called()
        for ok in [False, False, True, True]:
            collect.health(state, ok)
        self.assertEqual(notify.call_count, 2)
        self.assertIn("recovered", notify.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

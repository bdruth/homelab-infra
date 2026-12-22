"""Exercise the receipt check with no live archive or SSH access."""
import runpy
import sqlite3
import unittest
from pathlib import Path

check = runpy.run_path(str(Path(__file__).parents[1] / "files/agentsview-ingestion.py"))["check"]


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE sessions(agent, file_path, file_size, file_mtime, deleted_at)")

    def index(self, size, mtime, deleted=None):
        self.db.execute("INSERT INTO sessions VALUES ('codex','/sources/a',?,?,?)",
                        (size, mtime * 10**9 + 123, deleted))

    def test_missing_and_deleted(self):
        receipts = {"a": [100, 10, 90]}
        self.assertEqual(check(self.db, receipts, {}), receipts)
        self.index(10, 90, 100)
        self.assertEqual(check(self.db, receipts, {}), receipts)

    def test_growing_file_does_not_reset_clock(self):
        first = {"a": [100, 10, 90]}
        latest = {"a": [200, 20, 190]}
        self.assertEqual(check(self.db, latest, first), first)
        self.assertEqual(check(self.db, {}, first), first)
        self.index(10, 90)
        self.assertEqual(check(self.db, latest, first), latest)
        self.assertEqual(check(self.db, {}, first), {})

    def test_same_size_rewrite_and_catchup(self):
        self.index(20, 190)
        self.assertEqual(check(self.db, {"a": [200, 20, 190]}, {"a": [100, 10, 90]}), {})
        rewrite = {"a": [300, 20, 290]}
        self.assertEqual(check(self.db, rewrite, {}), rewrite)

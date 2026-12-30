"""Exercise the receipt check with no live archive or SSH access."""
import hashlib
import os
import runpy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

check = runpy.run_path(str(Path(__file__).parents[1] / "files/agentsview-ingestion.py"))["check"]


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE sessions(agent, file_path, file_size, file_mtime, deleted_at, file_hash)"
        )
        source_tree = tempfile.TemporaryDirectory()
        self.addCleanup(source_tree.cleanup)
        self.root = Path(source_tree.name).resolve()

    def index(self, size, mtime, deleted=None, digest=None):
        self.db.execute(
            "INSERT INTO sessions VALUES ('codex','/sources/a',?,?,?,?)",
            (size, mtime * 10**9 + 123, deleted, digest),
        )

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

    def test_same_bytes_with_older_mirror_timestamp(self):
        contents = b"indexed data"
        source = self.root / "a"
        source.write_bytes(contents)
        os.utime(source, (90, 90))
        self.index(len(contents), 729, digest=hashlib.sha256(contents).hexdigest())
        receipt = {"a": [100, len(contents), 90]}

        self.assertEqual(check(self.db, receipt, receipt, self.root), {})
        with patch.dict(check.__globals__, {"HASH_READ_LIMIT": len(contents)}):
            self.assertEqual(check(self.db, receipt, receipt, self.root), receipt)

        os.utime(source, (91, 91))
        self.assertEqual(check(self.db, receipt, receipt, self.root), receipt)
        source.write_bytes(b"changed data")
        os.utime(source, (90, 90))
        self.assertEqual(check(self.db, receipt, receipt, self.root), receipt)
        source.unlink()
        self.assertEqual(check(self.db, receipt, receipt, self.root), receipt)

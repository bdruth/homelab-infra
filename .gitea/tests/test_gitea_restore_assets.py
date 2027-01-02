"""Exercise the isolated Gitea local asset-tree acceptance checks."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

CHECKER = Path(__file__).resolve().parents[2] / "infrastructure/nas/gitea-restore/check-asset-parity.py"
STORES = ("attachments", "lfs", "avatars", "repo-avatars", "packages", "actions_log", "actions_artifacts")


class AssetParityTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.app = self.root / "application"
        self.config = self.app / "gitea/conf/app.ini"
        self.config.parent.mkdir(parents=True)
        self.config.write_text("[server]\nAPP_DATA_PATH = /data/gitea\n[lfs]\nPATH = /data/custom-lfs\n")
        for store in STORES:
            self.location(store).mkdir()
            (self.location(store) / "payload").write_bytes(b"example asset")

    def location(self, store):
        return self.app / "custom-lfs" if store == "lfs" else self.app / "gitea" / store

    def verify(self, *options):
        result = subprocess.run([sys.executable, CHECKER, self.app, *options], capture_output=True, check=False)
        self.assertEqual(result.stderr, b"")
        return result.returncode, json.loads(result.stdout)

    def test_preserves_every_store_and_detects_same_size_change(self):
        status, receipt = self.verify()
        self.assertEqual(status, 0)
        self.assertEqual(set(receipt["stores"]), set(STORES))
        self.assertTrue(all(store["files"] == 1 for store in receipt["stores"].values()))
        baseline = self.root / "baseline.json"
        baseline.write_text(json.dumps(receipt))
        self.assertEqual(self.verify("--previous", baseline)[0], 0)
        (self.location("lfs") / "payload").write_bytes(b"changed asset")
        status, result = self.verify("--previous", baseline)
        self.assertEqual(status, 1)
        self.assertEqual(result["changed_stores"], ["lfs"])

    def test_checks_attachment_and_lfs_database_references(self):
        identifier = "ab000000-0000-0000-0000-000000000000"
        attachment = self.location("attachments") / "a" / "b" / identifier
        attachment.parent.mkdir(parents=True)
        attachment.write_bytes(b"test")
        oid = hashlib.sha256(b"example").hexdigest()
        lfs = self.location("lfs") / oid[:2] / oid[2:4] / oid[4:]
        lfs.parent.mkdir(parents=True)
        lfs.write_bytes(b"example")
        references = self.root / "references.json"
        rows = {"attachments": [[identifier, 4]], "lfs": [[oid, 7], [oid, 7]]}
        references.write_text(json.dumps(rows))
        status, receipt = self.verify("--references", references)
        self.assertEqual(status, 0)
        self.assertEqual(receipt["references"]["lfs"]["objects"], 1)
        baseline = self.root / "baseline.json"
        baseline.write_text(json.dumps(receipt))
        self.assertEqual(self.verify("--references", references, "--previous", baseline)[0], 0)
        self.assertEqual(self.verify("--previous", baseline)[1]["error"], "asset_reference_inventory_changed")
        rows["attachments"] = []
        references.write_text(json.dumps(rows))
        self.assertEqual(
            self.verify("--references", references, "--previous", baseline)[1]["error"],
            "asset_reference_inventory_changed",
        )
        lfs.write_bytes(b"invalid")
        self.assertEqual(self.verify("--references", references)[1]["error"], "lfs_content_digest_mismatch")
        lfs.unlink()
        self.assertEqual(self.verify("--references", references)[1]["error"], "missing_referenced_asset")
        rows["lfs"] = [[oid, 7], [oid, 8]]
        references.write_text(json.dumps(rows))
        self.assertEqual(self.verify("--references", references)[1]["error"], "conflicting_lfs_reference")

    def test_missing_and_invalid_attachments_fail_without_leaking_identifiers(self):
        identifier = "ab000000-0000-0000-0000-000000000000"
        references = self.root / "references.json"
        references.write_text(json.dumps({"attachments": [[identifier, 4]], "lfs": []}))
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(self.verify("--references", references), (1, {
            "accepted": False, "error": "missing_referenced_asset",
        }))
        attachment = self.location("attachments") / "a" / "b" / identifier
        attachment.parent.mkdir(parents=True)
        attachment.touch()
        self.assertEqual(self.verify("--references", references)[1]["error"], "referenced_asset_size_mismatch")
        references.write_text(json.dumps({"attachments": [["../../private-file", 4]], "lfs": []}))
        self.assertEqual(self.verify("--references", references), (1, {
            "accepted": False, "error": "invalid_attachment_reference",
        }))

    def test_missing_actions_artifacts_refuses_the_baseline(self):
        (self.location("actions_artifacts") / "payload").unlink()
        self.location("actions_artifacts").rmdir()
        self.assertEqual(self.verify()[0], 1)

    def test_refuses_symlinks_without_reading_the_target(self):
        entry = self.location("avatars") / "payload"
        entry.unlink()
        entry.symlink_to(self.config)
        self.assertEqual(self.verify(), (1, {"accepted": False, "error": "unsupported_archive_entry"}))

    def test_refuses_external_and_ambiguous_storage(self):
        for suffix, error in (
            ("[storage.lfs]\nSTORAGE_TYPE = minio\n", "nonlocal_storage_requires_verification"),
            ("[storage.lfs]\nPATH = /data/other-lfs\n", "ambiguous_storage_path"),
            ("[storage]\nPATH = /data/shared\n", "shared_storage_path_requires_verification"),
            ("[storage.actions_log]\nPATH = /outside-data\n", "storage_outside_data_mount"),
            ("[storage.actions_log]\nPATH = /data/custom-lfs/extra\n", "overlapping_storage_paths"),
        ):
            with self.subTest(error=error):
                original = self.config.read_text()
                try:
                    self.config.write_text(original + suffix)
                    self.assertEqual(self.verify(), (1, {"accepted": False, "error": error}))
                finally:
                    self.config.write_text(original)


if __name__ == "__main__":
    unittest.main()

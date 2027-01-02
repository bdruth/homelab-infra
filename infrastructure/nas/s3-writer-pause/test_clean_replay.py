from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from clean_replay import plan_replay, replay


def checkpoint():
    pass


def row(version, latest):
    return {"kind": "Version", "version": version, "latest": latest,
            "size": 1, "etag": '"fixture"', "modified": "2025-01-01T00:00:00Z", "storage": "STANDARD"}


class CleanReplayTest(unittest.TestCase):
    def test_versioned_plan_keeps_an_explicit_historical_null(self):
        source = Mock()
        source.get_bucket_versioning.return_value = {"Status": "Enabled"}
        entries = {"key": [row("newer", True), row("null", False)]}
        with patch("clean_replay.versions", return_value=entries):
            plan = plan_replay(source, ["archive"], checkpoint)
        self.assertEqual(plan["archive"]["records"]["key"][1]["version"], "null")

    def test_versioned_plan_refuses_missing_id(self):
        source = Mock()
        source.get_bucket_versioning.return_value = {"Status": "Enabled"}
        with patch("clean_replay.versions", return_value={"key": [row(None, True)]}):
            with self.assertRaisesRegex(ValueError, "omitted an object version"):
                plan_replay(source, ["archive"], checkpoint)

    def test_suspended_source_is_refused(self):
        source = Mock()
        source.get_bucket_versioning.return_value = {"Status": "Suspended"}
        with self.assertRaisesRegex(ValueError, "Unsupported source versioning"):
            plan_replay(source, ["archive"], checkpoint)
        source.list_object_versions.assert_not_called()

    def test_changed_source_prevents_opening_map_or_writing_target(self):
        source, target = Mock(), Mock()
        wanted = {"archive": {"mode": "Enabled", "records": {"key": [row("old", True)]}}}
        actual = {"archive": {"mode": "Enabled", "records": {"key": [row("new", True)]}}}
        with tempfile.TemporaryDirectory() as directory, patch("clean_replay.private_network"):
            with patch("clean_replay.plan_replay", return_value=actual):
                with self.assertRaisesRegex(ValueError, "changed before replay"):
                    replay(source, target, wanted, Path(directory), checkpoint)
            self.assertEqual(list(Path(directory).iterdir()), [])
        target.create_bucket.assert_not_called()

    def test_replay_refuses_to_overwrite_any_retained_target_bucket(self):
        target = Mock()
        with tempfile.TemporaryDirectory() as directory, patch("clean_replay.private_network"):
            with self.assertRaisesRegex(ValueError, "overlap the retained target seed"):
                replay(Mock(), target, {"archive": {}}, Path(directory), checkpoint, existing_buckets=["archive"])
            self.assertEqual(list(Path(directory).iterdir()), [])
        target.create_bucket.assert_not_called()

    def test_changed_source_after_copy_leaves_an_unpublished_partial_map(self):
        source, target = Mock(), Mock()
        old = row("old", True)
        expected = {"archive": {"mode": "Enabled", "records": {"key": [old]}}}
        copied = {"archive": {"mode": "Enabled", "records": {"key": [row("copied", True)]}}}
        changed = {"archive": {"mode": "Enabled", "records": {"key": [row("changed", True)]}}}
        with tempfile.TemporaryDirectory() as directory, patch("clean_replay.private_network"):
            path = Path(directory)
            with patch("clean_replay.plan_replay", side_effect=[expected, changed]):
                with patch("clean_replay.target_inventory", side_effect=[{}, copied]):
                    with patch("clean_replay.copy_version", return_value={"target_version": "copied"}):
                        with patch("clean_replay.verify_visibility"):
                            with self.assertRaisesRegex(ValueError, "changed during replay"):
                                replay(source, target, expected, path, checkpoint)
            self.assertTrue((path / "version-map.partial.jsonl").is_file())
            self.assertFalse((path / "version-map.jsonl").exists())


if __name__ == "__main__":
    unittest.main()

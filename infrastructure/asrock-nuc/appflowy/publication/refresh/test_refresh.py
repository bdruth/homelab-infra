"""Isolated tests. Never read private credentials or mutate the live site."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refresh

WORKSPACE = "00000000-0000-4000-8000-000000000000"
FIRST = "00000000-0000-4000-8000-000000000001"
SECOND = "00000000-0000-4000-8000-000000000002"
PUBLISHED = "2026-10-10T16:30:00.123456Z"
REV = dict(length=0, name="Guest guide", published=PUBLISHED, edited="100")


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(workspace=WORKSPACE, namespace="test", view=FIRST, slug="welcome")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pages = Path(tmp.name)
        self.target = self.pages / (FIRST + ".json")
        self.cache = self.pages / ("last-" + FIRST)
        self.first = b"previous"
        self.target.write_bytes(self.first)
        self.active = [dict(view=FIRST, slug="welcome"), dict(view=SECOND, slug="second")]

    def run_refresh(self):
        return refresh.refresh(self.cfg, self.target, self.cache)

    def run_all(self):
        with patch.object(refresh, "publications", return_value=self.active):
            refresh.refresh_all(self.cfg, self.pages, self.pages)

    def test_inactive(self):
        with patch.object(refresh, "revision", return_value=None), \
                patch.object(refresh, "load_state") as load:
            self.assertEqual(self.run_refresh(), "publication inactive")
            load.assert_not_called()
        self.assertEqual(self.first, self.target.read_bytes())

    def test_changed_during_render(self):
        with patch.object(refresh, "revision", side_effect=[{"length": 1}, None]), \
                patch.object(refresh, "load_state", return_value=b""), \
                patch.object(refresh, "candidate", return_value=b"wrong"):
            with self.assertRaises(ValueError):
                self.run_refresh()
        self.assertEqual(self.first, self.target.read_bytes())

    def test_offloaded_change_during_render(self):
        with patch.object(refresh, "revision", return_value={"length": 0}), \
                patch.object(refresh, "load_state", side_effect=[b"first", b"second"]), \
                patch.object(refresh, "candidate", return_value=b"stale"):
            with self.assertRaisesRegex(ValueError, "object changed"):
                self.run_refresh()
        self.assertEqual(self.first, self.target.read_bytes())
        self.assertFalse(self.cache.exists())

    def test_read_only_queries(self):
        with patch.object(refresh.subprocess, "check_output", return_value=b"") as call:
            self.assertEqual(refresh.publications(self.cfg), [])
            self.assertIsNone(refresh.revision(self.cfg))
        for args, kwargs in call.call_args_list:
            self.assertIn("workspace=" + WORKSPACE, args[0])
            self.assertIn("namespace=test", args[0])
            sql = kwargs["input"].decode()
            self.assertIn("BEGIN READ ONLY", sql)
            self.assertIn("p.unpublished_at IS NULL", sql)
            self.assertIn("c.deleted_at IS NULL", sql)
            self.assertIn("af_folder_view_deletion", sql)
            self.assertIn("p.view_id::text", sql)
        self.assertIn("slug=welcome", call.call_args.args[0])
        self.assertIn("view=" + FIRST, call.call_args.args[0])

    def test_new_edit_and_rename(self):
        with patch.object(refresh, "revision", return_value=REV), \
                patch.object(refresh, "load_state", return_value=b"first") as load, \
                patch.object(refresh, "candidate", side_effect=lambda cfg, state, rev: state) as render, \
                patch.object(refresh, "replace", Path.write_bytes):
            self.assertEqual(self.run_refresh(), "updated")
            load.return_value = b"saved edit"
            self.assertEqual(self.run_refresh(), "updated")
            self.assertEqual(self.target.read_bytes(), b"saved edit")
            self.assertEqual(self.run_refresh(), "unchanged")
            self.assertEqual(render.call_count, 2)
            self.cfg["slug"] = "changed"
            self.run_refresh()
            self.assertEqual(render.call_count, 3)

    def test_discover_and_prune(self):
        with patch.object(refresh, "revision", return_value=REV), \
                patch.object(refresh, "load_state", return_value=b"sample"), \
                patch.object(refresh.subprocess, "check_output", return_value=b'{"children":[]}'), \
                patch.object(refresh, "replace", Path.write_bytes):
            self.run_all()
            for entry in self.active:
                path = self.pages / (entry["view"] + ".json")
                header, body = path.read_bytes().split(b"\n")
                self.assertEqual(json.loads(header), dict(published=PUBLISHED, edited=100))
                page = json.loads(body)
                self.assertEqual(page["view"]["viewId"], entry["view"])
                self.assertEqual(page["publishName"], entry["slug"])
                self.assertEqual(page["namespace"], "test")
                self.assertEqual(page["document"], {"children": []})
            self.active.pop(0)
            self.run_all()
            self.assertFalse(self.target.exists())
            self.assertFalse(self.cache.exists())
            self.assertTrue((self.pages / (SECOND + ".json")).exists())

    def test_failed_page_isolated(self):
        with patch.object(refresh, "refresh", side_effect=[ValueError("hidden"), "unchanged"]) as run, \
                patch.object(sys, "stderr", io.StringIO()) as log:
            with self.assertRaises(ValueError):
                self.run_all()
            self.assertEqual(run.call_count, 2)
            self.assertNotIn("hidden", log.getvalue())
            self.assertEqual(self.first, self.target.read_bytes())

    def test_storage_backoff(self):
        with patch.dict(os.environ, {"RUNTIME_DIRECTORY": str(self.pages)}), \
                patch.object(refresh, "refresh", side_effect=refresh.ObjectStorageUnavailable(503)) as run:
            with self.assertRaises(refresh.ObjectStorageUnavailable):
                self.run_all()
            run.assert_called_once()
            self.assertTrue(refresh.retry_ready())
            refresh.storage_retry_stamp().touch()
            self.assertFalse(refresh.retry_ready())
            with patch.object(time, "time", return_value=time.time() + 91):
                self.assertTrue(refresh.retry_ready())


if __name__ == "__main__":
    unittest.main()

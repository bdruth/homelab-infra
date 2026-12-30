"""Run on the publisher host using system Python and a private copy of the site."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import refresh


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((refresh.HERE / "config.json").read_bytes())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "document.json"
        self.cache = Path(tmp.name) / "last"
        self.target.write_bytes(refresh.TARGET.read_bytes())
        self.first = self.target.read_bytes()

    def run_refresh(self):
        return refresh.refresh(self.cfg, self.target, self.cache)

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

    def test_identity(self):
        self.cfg["slug"] = "different"
        with self.assertRaises(ValueError):
            self.run_refresh()

    def test_new_edit(self):
        # Work on an in-memory clone. Include orphaned text that must stay hidden.
        version = refresh.revision(self.cfg)
        state = refresh.load_state(self.cfg, version)
        program = """
import pycrdt as y, sys
d = y.Doc()
d.apply_update(sys.stdin.buffer.read())
content = d.get('data', type=y.Map)['document']
texts = content['meta']['text_map']
texts['orphan-probe'] = y.Text('MUST-NEVER-LEAK')
key = next(b['external_id'] for b in content['blocks'].values() if b['ty']=='paragraph')
texts[key].insert(0, 'SYNTHETIC-SAVED-EDIT')
sys.stdout.buffer.write(d.get_update())
"""
        changed = refresh.subprocess.check_output(
            [refresh.HERE / "venv/bin/python", "-IB", "-c", program],
            input=state, cwd="/", env={}, user="nobody", group="nogroup", extra_groups=())
        # Prime the real cache, then change only the object with frozen SQL
        # metadata. The very next poll must pick up the edit.
        with patch.object(refresh, "revision", return_value=dict(version, length=0)), \
                patch.object(refresh, "load_state", return_value=state) as load:
            self.run_refresh()
            self.assertNotIn(b"SYNTHETIC-SAVED-EDIT", self.target.read_bytes())
            load.return_value = changed
            self.assertEqual(self.run_refresh(), "updated")
            with patch.object(refresh, "candidate") as convert:
                self.assertEqual(self.run_refresh(), "unchanged")
                convert.assert_not_called()
        data = self.target.read_bytes()
        self.assertEqual(data.count(b"SYNTHETIC-SAVED-EDIT"), 2)
        self.assertNotIn(b"MUST-NEVER-LEAK", data)
        self.assertEqual(refresh.candidate(self.cfg, state).count(b"SYNTHETIC-SAVED-EDIT"), 0)


if __name__ == "__main__":
    unittest.main()

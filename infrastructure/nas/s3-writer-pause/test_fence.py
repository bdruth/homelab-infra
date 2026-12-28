"""Regression coverage for writer scope and workflow edits during the drain."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fence


class PauseTest(unittest.TestCase):
    def test_old_workflow_scope_can_restore_but_cannot_confirm_a_hold(self):
        amazon = "bruth/amazon-to-monarch/sync.yml"
        configured = {"/".join(workflow) for workflow in fence.WORKFLOWS}
        self.assertIn(amazon, configured)
        original = configured - {amazon}
        old = {"phase": "drained", "workflow_before": dict.fromkeys(original),
               "changed_workflows": sorted(original)}
        fence.verify_journal_workflows(old, fence.WORKFLOWS, allow_previous=True)
        with self.assertRaisesRegex(RuntimeError, "scope differs"):
            fence.check_held(None, None, old)

        old["changed_workflows"].append(amazon)
        with self.assertRaisesRegex(RuntimeError, "unexpected workflow"):
            fence.verify_journal_workflows(old, fence.WORKFLOWS, allow_previous=True)

    def test_old_plan_cannot_start_a_pause(self):
        amazon = "bruth/amazon-to-monarch/sync.yml"
        metadata = {"/".join(workflow): {"state": "active", "contents_sha": "unchanged"}
                    for workflow in fence.WORKFLOWS}
        self.assertIn(amazon, metadata)
        blue = {"enabled": True, "sha256": "original"}
        with tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / "journal.json"
            expected = {"blue": blue, "workflows": {key: state for key, state in metadata.items() if key != amazon}}
            observed = {"blue": blue, "workflows": metadata}
            with patch.object(fence, "inspect", return_value=observed):
                with self.assertRaisesRegex(RuntimeError, "run plan again"):
                    fence.pause(None, None, journal, expected)
            self.assertFalse(journal.exists())

    def test_workflow_edit_during_drain_leaves_that_writer_disabled(self):
        workflows = (
            ("example", "flight", "poll.yml"),
            ("example", "infra", "deploy.yml"),
        )
        changed, other = ("/".join(workflow) for workflow in workflows)
        states = {
            changed: {"state": "active", "contents_sha": "flight-before"},
            other: {"state": "active", "contents_sha": "infra-before"},
        }
        before = {
            "workflows": {identifier: dict(row) for identifier, row in states.items()},
            "blue": {"enabled": True, "sha256": "original", "paused_sha256": "paused"},
        }
        cron_state = {"enabled": True, "sha256": "original", "paused_sha256": "paused"}
        mutations = []

        def snapshot(_api, key):
            return dict(states["/".join(key)])

        def api(method, url):
            self.assertEqual(method, "PUT")
            identifiers = {fence.workflow_url(key): "/".join(key) for key in workflows}
            target, action = url.rsplit("/", 1)
            mutations.append((identifiers[target], action))
            states[identifiers[target]]["state"] = "disabled" if action == "disable" else "active"

        def cron(host, action, *_args):
            self.assertEqual(host, fence.BLUE)
            self.assertIn(action, ("pause", "restore"))
            cron_state["enabled"] = action == "restore"
            cron_state["sha256"] = "original" if cron_state["enabled"] else "paused"
            if action == "pause":
                states[changed]["contents_sha"] = "flight-edited"
            return dict(cron_state)

        def inspect(_api, _cron, selected):
            self.assertEqual(selected, workflows)
            return {
                "workflows": {
                    identifier: dict(row, writing_runs={})
                    for identifier, row in states.items()
                },
                "blue": dict(cron_state, backup_pids=[]),
            }

        with tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / "journal.json"
            with (
                patch.object(fence, "inspect", side_effect=inspect),
                patch.object(fence, "workflow_snapshot", side_effect=snapshot),
                self.assertRaisesRegex(RuntimeError, "writer restoration requires attention"),
            ):
                fence.pause(api, cron, journal, before, workflows, quiet=0, period=0)

            checkpoint = json.loads(journal.read_text())
            self.assertEqual(checkpoint["phase"], "restore_failed")
            self.assertEqual(checkpoint["changed_workflows"], [changed])

        self.assertTrue(cron_state["enabled"])
        self.assertEqual(cron_state["sha256"], "original")
        self.assertEqual(states[changed]["state"], "disabled")
        self.assertEqual(states[other]["state"], "active")
        self.assertEqual(mutations, [(changed, "disable"), (other, "disable"), (other, "enable")])


if __name__ == "__main__":
    unittest.main()

import copy
import json
from pathlib import Path
import tempfile
import unittest

from tailnet_dns import held, lock_urls, pause, restore


class Timer:
    def __init__(self, active="active"):
        self.state = {
            "identity": {"boot": "boot", "enablement": "enabled", "files": {"service": "digest"}},
            "active": active,
            "active_since": "10",
            "timer_job": "",
            "service": {
                "ActiveState": "inactive", "Result": "success", "MainPID": "0",
                "ControlPID": "0", "Job": "", "InvocationID": "before", "InactiveEnterTimestampMonotonic": "20",
            },
        }
        self.operations = []

    def snapshot(self):
        return copy.deepcopy(self.state)

    def stop(self):
        self.operations.append("stop")
        self.state["active"] = "inactive"

    def start(self):
        self.operations.append("start")
        self.state["active"] = "active"


def clear_objects():
    return [200, 404]


class TailnetDnsHoldTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = Path(directory.name) / "timer.json"
        self.timer = Timer()

    def record(self):
        return json.loads(self.journal.read_text())

    def test_restores_only_the_original_timer_activity(self):
        pause(self.timer, clear_objects, self.journal, self.timer.snapshot())
        record = self.record()
        self.assertEqual(record["phase"], "held")
        self.assertEqual(self.timer.operations, ["stop"])
        restore(self.timer, self.journal, record)
        restore(self.timer, self.journal, self.record())
        self.assertEqual(self.timer.operations, ["stop", "start"])
        self.assertEqual(self.timer.state["identity"], record["prior"]["identity"])

    def test_preserves_an_already_inactive_timer(self):
        self.timer.state["active"] = "inactive"
        pause(self.timer, clear_objects, self.journal, self.timer.snapshot())
        restore(self.timer, self.journal, self.record())
        self.assertEqual(self.timer.operations, [])
        self.assertEqual(self.timer.state["active"], "inactive")

    def test_existing_lock_rolls_back_the_pause(self):
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            pause(self.timer, lambda: [200, 200], self.journal, self.timer.snapshot())
        self.assertEqual(self.timer.operations, ["stop", "start"])
        self.assertEqual(self.record()["phase"], "restored")

    def test_busy_service_is_neither_stopped_nor_probed(self):
        self.timer.state["service"].update(ActiveState="activating", MainPID="123")
        with self.assertRaisesRegex(RuntimeError, "did not drain"):
            pause(self.timer, lambda: self.fail("checked S3 while busy"), self.journal,
                  self.timer.snapshot(), timeout=0)
        self.assertEqual(self.timer.operations, ["stop", "start"])

    def test_completed_manual_run_invalidates_an_existing_hold(self):
        pause(self.timer, clear_objects, self.journal, self.timer.snapshot())
        record = self.record()
        self.timer.state["service"]["InvocationID"] = "manual"
        with self.assertRaisesRegex(RuntimeError, "ran after the pause"):
            held(self.timer, clear_objects, record["prior"]["identity"], record["held"])

    def test_timer_restart_invalidates_a_hold_even_without_a_new_service_invocation(self):
        pause(self.timer, clear_objects, self.journal, self.timer.snapshot())
        record = self.record()
        self.timer.state["active_since"] = "later"
        with self.assertRaisesRegex(RuntimeError, "timer restarted"):
            held(self.timer, clear_objects, record["prior"]["identity"], record["held"])

    def test_rechecks_writer_and_configuration_after_s3(self):
        pause(self.timer, clear_objects, self.journal, self.timer.snapshot())
        record = self.record()

        def drift():
            self.timer.state["identity"]["files"]["service"] = "edited"
            return [200, 404]

        with self.assertRaisesRegex(RuntimeError, "changed during"):
            held(self.timer, drift, record["prior"]["identity"], record["held"])
        with self.assertRaisesRegex(RuntimeError, "configuration changed"):
            restore(self.timer, self.journal, record)
        self.assertEqual(self.timer.operations, ["stop"])

    def test_pairs_only_the_configured_state_and_its_native_lock(self):
        backend = ('bucket = "state-bucket" # bucket\nkey = "dns/current state"\n'
                   'endpoints = {\n  s3 = "https://example.com" // HTTPS\n}')
        configuration = 'region = "main"\nuse_lockfile = true\nuse_path_style = true'
        self.assertEqual(
            lock_urls(backend, configuration),
            ("main", "https://example.com/state-bucket/dns/current%20state",
             "https://example.com/state-bucket/dns/current%20state.tflock"),
        )
        with self.assertRaisesRegex(RuntimeError, "HTTPS origin"):
            lock_urls(backend.replace("https:", "http:"), configuration)
        with self.assertRaisesRegex(RuntimeError, "use_lockfile"):
            lock_urls(backend, configuration.replace("use_lockfile = true", "use_lockfile = false"))


if __name__ == "__main__":
    unittest.main()

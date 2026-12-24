import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "files/agentsview-standby-health.py"
spec = importlib.util.spec_from_file_location("standby_health", SCRIPT)
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


HEALTHY = {
    "boot": "boot", "daemon": "daemon", "generation": "standby/start",
    "health": "healthy", "inactive_epoch": "old-cycle", "maintenance": False,
    "worker_running": False, "planned_restart": False,
}


class StandbyHealthTest(unittest.TestCase):
    def test_unhealthy_after_ready_and_deduplication(self):
        state, _, due = watch.evaluate({}, HEALTHY, 1)
        self.assertEqual(due, [])
        state, condition, due = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 10)
        self.assertEqual((condition, due), ("unhealthy", []))
        state, _, due = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 909)
        self.assertEqual(due, [])
        state, _, due = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 910)
        self.assertEqual(due, ["unhealthy"])
        state, _, due = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 1500)
        self.assertEqual(due, [])
        state, condition, _ = watch.evaluate(state, HEALTHY, 1520)
        self.assertIsNone(condition)
        state, _, _ = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 1600)
        _, _, due = watch.evaluate(state, dict(HEALTHY, health="unhealthy"), 2500)
        self.assertEqual(due, ["unhealthy"])

    def test_cold_start_has_separate_deadline(self):
        starting = dict(HEALTHY, health="starting")
        state, condition, due = watch.evaluate({}, starting, 10)
        self.assertEqual((condition, due), ("startup", []))
        unready = dict(starting, health="unhealthy")
        state, condition, due = watch.evaluate(state, unready, 5409)
        self.assertEqual((condition, due), ("startup", []))
        _, _, due = watch.evaluate(state, unready, 5410)
        self.assertEqual(due, ["startup"])

    def test_legacy_backup_and_unexpected_restarts(self):
        state, _, _ = watch.evaluate({}, HEALTHY, 50)
        planned = dict(HEALTHY, generation=None, health="unavailable", maintenance=True,
                       worker_running=True, inactive_epoch="current-cycle")
        state, condition, due = watch.evaluate(state, planned, 200)
        self.assertEqual((condition, due), (None, []))
        rotated = dict(planned, maintenance=False)
        state, condition, due = watch.evaluate(state, rotated, 4000)
        self.assertEqual((condition, due), (None, []))
        returned = dict(HEALTHY, daemon="new-daemon", generation="standby/return",
                        inactive_epoch="current-cycle")
        state, condition, due = watch.evaluate(state, returned, 4200)
        self.assertEqual((condition, due), (None, []))
        same_daemon_restart = dict(returned, generation="standby/restart", planned_restart=True)
        state, _, due = watch.evaluate(state, same_daemon_restart, 4300)
        self.assertEqual(due, ["restarted"])
        _, _, due = watch.evaluate(state, dict(same_daemon_restart, generation="standby/again"), 4301)
        self.assertEqual(due, [])

    def test_impaired_docker_and_unprovable_shutdown(self):
        state, _, _ = watch.evaluate({}, HEALTHY, 10)
        missing = dict(HEALTHY, generation=None, health="unavailable")
        state, _, _ = watch.evaluate(state, missing, 20)
        _, _, due = watch.evaluate(state, missing, 320)
        self.assertEqual(due, ["unavailable"])
        restarted = dict(HEALTHY, daemon="new-daemon", generation="standby/restart")
        _, _, due = watch.evaluate(state, restarted, 330)
        self.assertEqual(due, ["restarted"])
        _, _, due = watch.evaluate(state, dict(restarted, boot="new-boot"), 340)
        self.assertEqual(due, [])

    def test_only_matching_native_task_and_interval_admit_maintenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            log = base / "backup.log"
            log.write_text(
                "2026-12-23T06:00:19Z Host img_backup[7]: Cloud Backup Task has been started: task_ID: 14\n"
                "2026-12-23T06:00:20Z Host img_backup[8]: Cloud Backup Task has been started: task_ID: 140\n"
                "2026-12-23T06:00:21Z Host other[7]: Cloud Backup Task has been started: task_ID: 14\n"
            )
            offset = 1798005600
            starts = list(watch.backup_starts(log, offset))
            self.assertEqual(starts, [19])
            self.assertTrue(watch.planned_shutdown(19.8, 4000, starts))
            self.assertFalse(watch.planned_shutdown(24, 4000, starts))
            self.assertFalse(watch.planned_shutdown(19.8, 19.9, [150]))
            self.assertFalse(watch.planned_shutdown(5, 4000, [130]))
            proc = base / "7"
            proc.mkdir()
            (proc / "comm").write_bytes(b"img_backup\n")
            cmdline = proc / "cmdline"
            cmdline.write_bytes(b"\0".join((b"/usr/bin/img_backup", b"-B", b"-w", b"-k", b"140", b"")))
            self.assertFalse(watch.task14_worker(base))
            cmdline.write_bytes(b"\0".join((b"/usr/bin/img_backup", b"-B", b"-w", b"-k", b"14", b"")))
            self.assertTrue(watch.task14_worker(base))

    def test_notifier_failure_retries_and_success_is_not_repeated(self):
        unhealthy = dict(HEALTHY, health="unhealthy")
        with tempfile.TemporaryDirectory() as temporary:
            times = [1, 10, 910, 911, 1000]
            samples = [HEALTHY, unhealthy, unhealthy, unhealthy, unhealthy]
            replies = [subprocess.CalledProcessError(1, "notification fixture"), ""]
            with patch.object(watch, "STATE_DIR", Path(temporary)), \
                    patch.object(sys, "argv", ["watch"]), \
                    patch.object(watch.time, "monotonic", side_effect=times), \
                    patch.object(watch, "observe", side_effect=samples), \
                    patch.object(watch, "command", side_effect=replies) as send:
                watch.main()
                watch.main()
                with self.assertRaises(subprocess.CalledProcessError):
                    watch.main()
                watch.main()
                watch.main()
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args.args, (watch.NOTIFY, "@administrators", "AgentsView standby",
                                               watch.CONDITIONS["unhealthy"][1]))


if __name__ == "__main__":
    unittest.main()

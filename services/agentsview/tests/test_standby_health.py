import configparser
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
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
    def test_notification_package_preloads_all_monitor_texts(self):
        builder_path = (
            SCRIPT.parents[3] / "infrastructure/nas/agentsview-notifications/build-package.py"
        )
        builder_spec = importlib.util.spec_from_file_location("notification_package", builder_path)
        builder = importlib.util.module_from_spec(builder_spec)
        builder_spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "notices.spk"
            builder.build(package)
            with tarfile.open(package) as archive:
                info = archive.extractfile("INFO").read().decode()
                privilege = json.load(archive.extractfile("conf/privilege"))
                self.assertNotIn("conf/resource", archive.getnames())
                payload = archive.extractfile("package.tgz").read()
            self.assertEqual(privilege, {"defaults": {"run-as": "package"}})
            self.assertIn('dsmuidir="ui"\n', info)
            self.assertIn(f'dsmappname="{watch.NOTIFICATION_APP}"\n', info)
            package_id, section, _ = watch.NOTIFICATION_TEXT.split(":")
            self.assertIn(f'package="{package_id}"\n', info)
            with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
                apps = json.load(archive.extractfile("ui/config"))[".url"]
                self.assertEqual(set(apps), {watch.NOTIFICATION_APP})
                app = apps[watch.NOTIFICATION_APP]
                self.assertFalse(app["allUsers"])
                self.assertEqual(app["url"], f"3rdparty/{package_id}/index.html")
                self.assertIn("ui/index.html", archive.getnames())
                for size in (48, 64, 72, 256):
                    self.assertIn("ui/" + app["icon"].format(size), archive.getnames())
                strings = configparser.ConfigParser()
                strings.read_string(archive.extractfile("ui/texts/enu/strings").read().decode())
            keys = {"title", *(key.replace("-", "_") for key in watch.CONDITIONS)}
            self.assertEqual(set(app["preloadTexts"]), {f"{section}:{key}" for key in keys})
            self.assertEqual(set(strings[section]), keys)
            self.assertTrue(all(text.strip('"') for text in strings[section].values()))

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

    def test_backup_recovery_with_restamped_inactive_enter(self):
        old = dict(HEALTHY, daemon="50000000")
        state, _, _ = watch.evaluate({}, old, 80)
        planned = dict(old, generation=None, health="unavailable", maintenance=True,
                       worker_running=True, inactive_epoch="200000000")
        state, _, _ = watch.evaluate(state, planned, 220)
        returned = dict(HEALTHY, daemon="1254000000", generation="standby/return",
                        health="unhealthy", inactive_epoch="1253992000", completed_backup=(201, 1191))
        recovered, condition, due = watch.evaluate(state, returned, 1300)
        self.assertEqual((condition, due), ("startup", []))
        self.assertNotIn("expected_inactive", recovered)
        later_restart = dict(returned, daemon="1305000000", generation="standby/restart-again")
        _, _, due = watch.evaluate(recovered, later_restart, 1350)
        self.assertEqual(due, ["restarted"])
        for completed in ((25, 1191), (201, 1000), None):
            with self.subTest(completed=completed):
                _, _, due = watch.evaluate(state, dict(returned, completed_backup=completed), 1300)
                self.assertEqual(due, ["restarted"])

    def test_task14_end_receipt_uses_only_a_completed_interval(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = Path(temporary) / "backup.last"
            result.write_text(
                '[task_14]\nstart_time="1201"\nend_time="2191"\n'
                '[task_20]\nstart_time="1100"\nend_time="2190"\n'
            )
            self.assertEqual(watch.completed_task14(result, 1000), (201, 1191))
            result.write_text("[task_14]\nstart_time=1201\nend_time=1201\n")
            self.assertIsNone(watch.completed_task14(result, 1000))
            result.write_text("[task_20]\nstart_time=1201\nend_time=2191\n")
            self.assertIsNone(watch.completed_task14(result, 1000))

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
                state = json.loads((Path(temporary) / "state.json").read_text())
                self.assertEqual((state["condition"], state["pending"]), ("unhealthy", ["unhealthy"]))
                self.assertTrue(state["notified"])
                watch.main()
                watch.main()
        self.assertEqual(send.call_count, 2)
        send.assert_called_with(
            watch.NOTIFY,
            "-c",
            watch.NOTIFICATION_APP,
            "@administrators",
            watch.NOTIFICATION_TEXT + "title",
            watch.NOTIFICATION_TEXT + "unhealthy",
        )

    def test_restart_delivery_failure_keeps_the_new_generation_and_retries_once(self):
        restarted = dict(HEALTHY, daemon="new-daemon", generation="standby/restart")
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(watch, "STATE_DIR", Path(temporary)), \
                    patch.object(sys, "argv", ["watch"]), \
                    patch.object(watch.time, "monotonic", side_effect=[1, 10, 11, 12]), \
                    patch.object(watch, "observe", side_effect=[HEALTHY, restarted, restarted, restarted]), \
                    patch.object(watch, "command", side_effect=[OSError("notifier unavailable"), ""]) as send:
                watch.main()
                with self.assertRaises(OSError):
                    watch.main()
                state_path = Path(temporary) / "state.json"
                state = json.loads(state_path.read_text())
                self.assertEqual(state["generation"], restarted["generation"])
                self.assertEqual(state["pending"], ["restarted"])
                watch.main()
                watch.main()
                self.assertEqual(json.loads(state_path.read_text())["pending"], [])
        self.assertEqual(send.call_count, 2)

    def test_recovery_discards_a_pending_condition_alert(self):
        state, _, _ = watch.evaluate({}, HEALTHY, 1)
        unhealthy = dict(HEALTHY, health="unhealthy")
        state, _, _ = watch.evaluate(state, unhealthy, 20)
        state, _, _ = watch.evaluate(state, unhealthy, 920)
        state["pending"] = ["unhealthy"]
        with tempfile.TemporaryDirectory() as temporary:
            state_path = Path(temporary) / "state.json"
            state_path.write_text(json.dumps(state))
            with patch.object(watch, "STATE_DIR", Path(temporary)), \
                    patch.object(sys, "argv", ["watch"]), \
                    patch.object(watch.time, "monotonic", return_value=950), \
                    patch.object(watch, "observe", return_value=HEALTHY), \
                    patch.object(watch, "command") as send:
                watch.main()
            send.assert_not_called()
            self.assertEqual(json.loads(state_path.read_text())["pending"], [])


if __name__ == "__main__":
    unittest.main()

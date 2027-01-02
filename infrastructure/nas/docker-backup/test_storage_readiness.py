"""Regression fixtures for the NAS maintenance storage probe."""

import configparser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run
import storage_readiness as storage


IDLE = {"idle": True, "workers": {}, "nonterminal": {}}
QUIET_COUNTERS = (
    storage.VolumeSample("boot", 1, 1, 10, 20, 100),
    storage.VolumeSample("boot", 1, 13, 12, 25, 1300),
)


class StorageReadinessTest(unittest.TestCase):
    def sample(self, activity=IDLE, local=None, counters=QUIET_COUNTERS, threshold=25):
        with (patch.object(storage, "volume_sample", side_effect=counters),
              patch.object(storage, "backup_activity", return_value=activity) as backup,
              patch.object(storage, "local_backup_workers", return_value=local or {}),
              patch.object(storage.time, "sleep")):
            report = storage.observe(1, 12, threshold)
        backup.assert_called_with(storage.TASKS)
        return report

    def test_quiet_sample_reports_block_device_deltas(self):
        report = self.sample()
        self.assertEqual(report["state"], "quiet")
        self.assertEqual(report["intervals"], [{"seconds": 12, "read_bytes": 1024,
                                                "written_bytes": 2560, "busy_percent": 10,
                                                "backing_busy_percent": {}}])
        self.assertEqual(self.sample(threshold=None)["state"], "observed")

    def test_quiet_volume_with_busy_backing_device_blocks(self):
        before = QUIET_COUNTERS[0]._replace(backing_busy_ms=(("dm-3", 100), ("md5", 200)))
        after = QUIET_COUNTERS[1]._replace(backing_busy_ms=(("dm-3", 9580), ("md5", 1400)))
        report = self.sample(counters=(before, after))
        self.assertEqual(report["intervals"][0]["busy_percent"], 10)
        self.assertEqual(report["intervals"][0]["backing_busy_percent"], {"dm-3": 79, "md5": 10})
        self.assertEqual(report["state"], "busy")
        self.assertEqual(report["reasons"], ["backing_device_busy_above_limit"])
        report = self.sample(counters=(before, after), threshold=None)
        self.assertEqual(report["state"], "observed")

    def test_backing_counter_walks_all_layers_and_deduplicates_devices(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, busy in (("dm-4", 100), ("dm-1", 200), ("dm-3", 300), ("md5", 400)):
                device = root / name
                (device / "slaves").mkdir(parents=True)
                (device / "stat").write_text(f"0 0 0 0 0 0 0 0 0 {busy} 0\n")
            for parent, children in (("dm-4", ("dm-1", "dm-3")), ("dm-1", ("md5",)), ("dm-3", ("md5",))):
                for child in children:
                    (root / parent / "slaves" / child).symlink_to(root / child, target_is_directory=True)
            self.assertEqual(storage.backing_counters(root / "dm-4"), (("dm-1", 200), ("dm-3", 300), ("md5", 400)))
            self.assertEqual(storage.backing_counters(root / "md5"), ())

    def test_backing_device_changes_and_resets_fail_closed(self):
        before = QUIET_COUNTERS[0]._replace(backing_busy_ms=(("dm-3", 100),))
        for changed in ((), (("dm-2", 110),), (("dm-3", 99),)):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                self.sample(counters=(before, QUIET_COUNTERS[1]._replace(backing_busy_ms=changed)))

    def test_pruning_blocks_even_with_no_matching_workers(self):
        report = self.sample(activity={"idle": False, "workers": {}, "nonterminal": {"task_18": "version_deleting"}})
        self.assertEqual(report["state"], "busy")
        self.assertEqual(report["reasons"], ["hyper_backup_active_or_unknown"])

    def test_activity_at_either_end_of_an_interval_blocks(self):
        pruning = {"idle": False, "workers": {}, "nonterminal": {"task_18": "version_deleting"}}
        for sequence in ((pruning, IDLE), (IDLE, pruning)):
            with (self.subTest(sequence=sequence),
                  patch.object(storage, "volume_sample", side_effect=QUIET_COUNTERS),
                  patch.object(storage, "backup_activity", side_effect=sequence),
                  patch.object(storage, "local_backup_workers", return_value={}),
                  patch.object(storage.time, "sleep")):
                self.assertEqual(storage.observe(1, 12, 25)["state"], "busy")

    def test_consumption_above_limit_and_local_workers_are_reported(self):
        report = self.sample(local={"rustic_or_restic": 1}, threshold=5)
        self.assertEqual(report["state"], "busy")
        self.assertEqual(report["reasons"], ["local_backup_workers_present", "volume_busy_above_limit"])

    def test_resets_and_mount_replacements_fail_closed(self):
        for changed in (QUIET_COUNTERS[1]._replace(busy_ms=5), QUIET_COUNTERS[1]._replace(device=2)):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                self.sample(counters=(QUIET_COUNTERS[0], changed))

    def test_missing_task18_blocks_both_admission_paths(self):
        config = configparser.ConfigParser()
        config.read_dict({"task_14": {"result": "done"}, "task_20": {"result": "done"}})
        with (patch.object(run, "native_backup_status", return_value=config),
              patch.object(run, "backup_workers", return_value={})):
            self.assertEqual(run.backup_activity()["nonterminal"], {"task_18": "missing"})
            with (patch.object(storage, "volume_sample", side_effect=QUIET_COUNTERS),
                  patch.object(storage, "local_backup_workers", return_value={}),
                  patch.object(storage.time, "sleep")):
                report = storage.observe(1, 12, 25)
            self.assertEqual(report["state"], "busy")
            self.assertEqual(report["reasons"], ["hyper_backup_active_or_unknown"])

    def test_process_scan_detects_local_backups_and_native_helpers_without_task_id(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for number, name, args in (
                (1, "rustic", b"/usr/bin/rustic\0backup\0"),
                (2, "restic", b"/bin/restic\0version\0"),
                (3, "synoimgbkptool", b"/pkgs/synoimgbkptool\0-r\0"),
                (4, "img_backup", b"/pkgs/img_backup\0-B\0-k\x0018\0"),
                (5, "img_backup", b"/pkgs/img_backup\0-B\0-k18\0"),
            ):
                process = root / str(number)
                process.mkdir()
                (process / "comm").write_text(name)
                (process / "cmdline").write_bytes(args)
            with patch.object(storage, "PROC", root):
                self.assertEqual(storage.local_backup_workers(), {"rustic_or_restic": 1, "unkeyed_hyper_backup": 1})


if __name__ == "__main__":
    unittest.main()

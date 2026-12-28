import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hyper_backup_inventory as inventory


class JobInventoryTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.config = self.root / "backup.conf"
        self.config.write_text(
            '[task_14]\nrepo_id = "2"\nsched_id = "9"\nincheck_sched_id = "10"\n'
            'backup_folders = "PRIVATE_SOURCE"\n'
            '[task_20]\nrepo_id = "2"\nsched_id = 0\n'
            '[repo_2]\nremote_secret = "PRIVATE_CREDENTIAL"\n'
            'remote_url = "https://remote.example"\n'
        )
        for number, frequency in ((9, "once"), (10, "weekly"), (19, "daily")):
            (self.root / f"{number}.task").write_text(
                f'id="{number}"\nstate="enabled"\ntype="{frequency}"\ncmd="PRIVATE_COMMAND"\n'
            )

    def native(self, number):
        frequency = {9: "once", 10: "weekly", 19: "daily"}[number]
        return (f"ID: [{number}]\nState: [enabled]\nType: [{frequency}]\n"
                "CmdArgv: []\nCommand: [\nState: [ignored_command_text]\n]\n")

    def read(self):
        with patch.object(inventory, "scheduler_readback", side_effect=self.native):
            return inventory.capture(self.config, self.root, [19])

    def test_capture_joins_jobs_and_schedules_without_revealing_values(self):
        report = self.read()
        self.assertEqual(report["tasks"][14]["repository"], 2)
        self.assertEqual(report["tasks"][14]["integrity_schedule"], 10)
        self.assertIsNone(report["tasks"][20]["backup_schedule"])
        self.assertEqual(list(report["schedules"]), [9, 10, 19])
        self.assertEqual(report["schedules"][19]["type"], "daily")
        summary = json.dumps(report)
        for sensitive in ("PRIVATE", "remote.example", "ignored_command_text"):
            self.assertNotIn(sensitive, summary)

    def test_scope_fingerprints_change_with_repository_or_command(self):
        before = self.read()
        self.config.write_text(self.config.read_text().replace("PRIVATE_CREDENTIAL", "CHANGED_CREDENTIAL"))
        record = self.root / "19.task"
        record.write_text(record.read_text().replace("PRIVATE_COMMAND", "CHANGED_COMMAND"))
        after = self.read()
        self.assertEqual(before["tasks"], after["tasks"])
        self.assertNotEqual(before["repositories"], after["repositories"])
        self.assertNotEqual(before["schedules"][19], after["schedules"][19])
        self.assertEqual(before["schedules"][9], after["schedules"][9])

    def test_rejects_schedule_write_during_capture(self):
        def mutate(number):
            if number == 19:
                record = self.root / "9.task"
                record.write_text(record.read_text().replace("PRIVATE_COMMAND", "CHANGED_COMMAND"))
            return self.native(number)

        with patch.object(inventory, "scheduler_readback", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed during capture"):
                inventory.capture(self.config, self.root, [19])

    def test_rejects_native_mismatch(self):
        with patch.object(inventory, "scheduler_readback", return_value="ID: [9]\nState: [disabled]\nType: [once]\n"):
            with self.assertRaisesRegex(ValueError, "differs from the definition"):
                inventory.capture(self.config, self.root, [])

    def test_rejects_missing_repository_or_schedule(self):
        self.config.write_text(self.config.read_text().replace("[repo_2]", "[repo_3]"))
        with self.assertRaisesRegex(ValueError, "absent repository"):
            self.read()
        self.config.write_text(self.config.read_text().replace("[repo_3]", "[repo_2]"))
        with self.assertRaises(FileNotFoundError):
            inventory.capture(self.config, self.root, [22])


if __name__ == "__main__":
    unittest.main()

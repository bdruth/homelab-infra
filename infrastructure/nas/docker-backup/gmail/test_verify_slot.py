from datetime import date, datetime, timedelta, timezone
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

import verify_slot


class TestBackupSlot(unittest.TestCase):
    window = verify_slot.window_for(date(2026, 12, 30))
    slot = window.slot

    def log(self, when, message):
        return when.isoformat().replace("+00:00", "Z") + " " + message

    def start(self, when):
        return self.log(when, "[gyb] starting backup of fixture@example.test")

    def finish(self, when, code=0):
        return self.log(when, f"[gyb] backup finished at fixture, exit={code}")

    def sleep(self, when, minutes=1428):
        return self.log(when, f"[gyb] sleeping {minutes} minutes until next run")

    def normal(self, when):
        return [
            self.start(when),
            self.finish(when + timedelta(minutes=5)),
            self.sleep(when + timedelta(minutes=5, seconds=1)),
        ]

    def read(self, lines, observed=None):
        return verify_slot.evaluate(lines, self.window, observed or self.window.end)

    def test_next_day_does_not_affect_selected_slot(self):
        lines = self.normal(self.slot - timedelta(days=1)) + self.normal(self.slot)
        lines += self.normal(self.slot + timedelta(days=1))
        self.assertEqual(self.read(lines, self.slot + timedelta(days=2))["state"], "verified")

    def test_redacts_account_names(self):
        self.assertNotIn("fixture@example.test", str(self.read(self.normal(self.slot))))

    def test_rejects_duplicate_even_when_second_start_is_after_slot(self):
        lines = self.normal(self.slot) + self.normal(self.slot + timedelta(hours=3))
        with self.assertRaisesRegex(verify_slot.SlotError, "multiple_backup_starts"):
            self.read(lines)

    def test_rejects_early_recreation_backup(self):
        with self.assertRaisesRegex(verify_slot.SlotError, "start_outside_regular_slot"):
            self.read(self.normal(self.slot - timedelta(minutes=7)))

    def test_rejects_unmatched_finish_in_same_day(self):
        lines = [self.finish(self.slot - timedelta(minutes=1)), *self.normal(self.slot)]
        with self.assertRaisesRegex(verify_slot.SlotError, "finish_cannot_be_matched_to_start"):
            self.read(lines)

    def test_distinguishes_pending_from_missing_evidence(self):
        self.assertEqual(self.read([], self.slot)["state"], "pending")
        with self.assertRaisesRegex(verify_slot.SlotError, "regular_start_missing"):
            self.read([])
        self.assertEqual(self.read([self.start(self.slot)], self.slot)["state"], "pending")
        with self.assertRaisesRegex(verify_slot.SlotError, "backup_finish_missing"):
            self.read([self.start(self.slot)])

    def test_rejects_nonzero_backup_and_short_sleep(self):
        finish = self.slot + timedelta(minutes=5)
        lines = [self.start(self.slot), self.finish(finish, 1)]
        self.assertEqual(self.read(lines)["reason"], "backup_exit_nonzero")
        lines = [self.start(self.slot), self.finish(finish), self.sleep(finish, 45)]
        with self.assertRaisesRegex(verify_slot.SlotError, "normal_daily_sleep_not_proved"):
            self.read(lines)

    def test_a_sleep_from_before_this_backup_is_not_reused(self):
        lines = [
            self.sleep(self.slot - timedelta(minutes=2)),
            self.start(self.slot), self.finish(self.slot + timedelta(minutes=5)),
        ]
        with self.assertRaisesRegex(verify_slot.SlotError, "daily_sleep_missing"):
            self.read(lines)

    def test_future_lines_do_not_advance_current_observation(self):
        self.assertEqual(self.read(self.normal(self.slot), self.slot)["reason"], "awaiting_finish")

    def test_chicago_dst_is_resolved_without_inventing_time(self):
        with self.assertRaisesRegex(verify_slot.SlotError, "local_slot_does_not_exist"):
            verify_slot.window_for(date(2027, 3, 14))
        expected = datetime(2027, 11, 7, 8, tzinfo=timezone.utc)
        self.assertEqual(verify_slot.window_for(date(2027, 11, 7)).slot, expected)

    @patch("verify_slot.subprocess.run")
    @patch("verify_slot.inspect")
    def test_logs_are_bounded_and_generation_change_is_rejected(self, inspect, run):
        old = ["old", "running", "2026-12-30T06:31:00Z", "0", "image"]
        inspect.side_effect = [old, ["different", *old[1:]]]
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        observed = self.window.end + timedelta(days=1)
        with self.assertRaisesRegex(verify_slot.SlotError, "container_changed_during_observation"):
            verify_slot.read_seat("gyb", "image", self.window, observed)
        command = run.call_args.args[0]
        self.assertEqual(command[-5:], ["--since", self.window.start.isoformat(),
                                         "--until", self.window.end.isoformat(), "old"])

    @patch("verify_slot.inspect")
    def test_staged_generation_must_match_receipt(self, inspect):
        inspect.return_value = ["id", "running", "2026-12-30T06:31:00Z", "0", "image"]
        with self.assertRaisesRegex(verify_slot.SlotError, "container_differs_from_verified_handoff"):
            verify_slot.read_seat("gyb", "image", self.window, self.slot, "2026-12-30T06:30:00Z")


    @patch("verify_slot.verify_scheduler_mounts")
    @patch("verify_slot.subprocess.run")
    @patch("verify_slot.inspect")
    def test_expected_midnight_restart_keeps_persistent_schedule(self, inspect, run, mounts):
        inspect.return_value = ["id", "running", "2026-12-30T06:40:00Z", "0", "image"]
        run.return_value.stdout = "\n".join(self.normal(self.slot))
        run.return_value.stderr = ""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        claim = directory / "state" / "gyb" / "2026-12-30"
        observed = self.slot + timedelta(minutes=17)
        parameters = ("gyb", "image", self.window, observed, "2026-12-30T03:10:00Z")
        with self.assertRaisesRegex(verify_slot.SlotError, "persistent_slot_claim_missing"):
            verify_slot.read_seat(*parameters, scheduler=directory)
        claim.mkdir(parents=True)
        self.assertEqual(verify_slot.read_seat(*parameters, scheduler=directory)["state"], "verified")
        mounts.assert_called_with("gyb", directory)

    @patch("verify_slot.subprocess.check_output")
    def test_wrong_store_bind_cannot_validate_persistent_schedule(self, inspect):
        inspect.return_value = '[["/bin/bash","/cutover/scheduled-entrypoint.sh"],[]]'
        with self.assertRaisesRegex(verify_slot.SlotError, "persistent_scheduler_mounts_do_not_match_handoff"):
            verify_slot.verify_scheduler_mounts("gyb", Path("/fixture"))


if __name__ == "__main__":
    unittest.main()

"""Test AWEKAS request admission without network access."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class AbortedPost(Exception):
    pass


class FailedPost(Exception):
    pass


class Publisher:
    def __init__(self, _engine, options):
        self.archive_thread = options.get("thread")

    def shutDown(self):
        self.shutdown_called = True


restx = ModuleType("weewx.restx")
restx.AbortedPost = AbortedPost
restx.FailedPost = FailedPost
restx.StdAWEKAS = Publisher
restx.StdStationRegistry = Publisher
with patch.dict(sys.modules, {"weewx": ModuleType("weewx"), "weewx.restx": restx}):
    exported = runpy.run_path(str(Path(__file__).with_name("publisher_pacing.py")))


class RequestPacingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "pacing.sqlite3"
        self.clock = Mock(return_value=600.0)
        self.boot = Path(folder.name) / "boot"
        self.boot.write_text("fixture-boot\n", encoding="utf-8")
        self.scope = exported["claim_awekas_request"].__globals__

    def candidate(self, protocol="AWEKAS"):
        thread = SimpleNamespace(protocol_name=protocol, post_interval=300, lastpost=1000,
                                 post_with_retries=Mock(), post_request=Mock(return_value=200))
        cls = exported["Paced" + protocol]
        service = cls(None, {"thread": thread})
        service.state_path = self.db
        if protocol == "AWEKAS":
            self.service = service
            self.wait = Mock(side_effect=self.advance_wait)
            service._request_stop.wait = self.wait
        return thread

    def test_request_starts_and_retries_share_one_gate(self):
        transport = self.candidate()
        with patch.dict(self.scope, boot_seconds=self.clock, BOOT_ID_PATH=self.boot):
            self.assertEqual(transport.post_request(object()), 200)
            self.clock.return_value = 605.0
            with self.assertRaisesRegex(FailedPost, "minimum request spacing"):
                transport.post_request(object())
            # A replacement publisher must honor the claim too.
            retry = self.candidate()
            self.clock.return_value = 900.0
            self.assertEqual(retry.post_request(object()), 200)

    def test_small_wait_reserves_only_when_eligible(self):
        transport = self.candidate()
        with patch.dict(self.scope, boot_seconds=self.clock, BOOT_ID_PATH=self.boot):
            transport.post_request(object())
            self.clock.return_value = 897.0
            transport.post_request(object())
            self.wait.assert_called_once_with(3.0)

    def test_fresh_record_waits_past_the_retry_budget(self):
        transport = self.candidate()
        dates = []
        with patch.dict(self.scope, boot_seconds=self.clock, BOOT_ID_PATH=self.boot):
            transport.post_request(object())
            dates.append(self.clock.return_value)
            transport.lastpost += 300
            self.clock.return_value = 851.0
            transport.post_request(object())
            dates.append(self.clock.return_value)
            self.wait.assert_called_once_with(49.0)
            self.assertEqual(dates, [600.0, 900.0])

    def test_shutdown_interrupts_fresh_wait_without_claiming_it(self):
        transport = self.candidate()

        def stop(_seconds):
            self.service.shutDown()
            return True

        with patch.dict(self.scope, boot_seconds=self.clock, BOOT_ID_PATH=self.boot):
            transport.post_request(object())
            transport.lastpost += 300
            self.clock.return_value = 851.0
            self.wait.side_effect = stop
            with self.assertRaisesRegex(AbortedPost, "publisher is stopping"):
                transport.post_request(object())
            with self.assertRaises(AbortedPost):
                transport.post_request(object())
            self.wait.assert_called_once_with(49.0)
            self.assertTrue(self.service.shutdown_called)
            with sqlite3.connect(self.db) as database:
                self.assertEqual(database.execute(
                    "SELECT started FROM awekas_request_pacing"
                ).fetchone(), (600.0,))

    def advance_wait(self, seconds):
        self.clock.return_value += seconds
        return False

    def test_concurrent_publishers_share_one_reservation(self):
        claim = exported["claim_awekas_request"]
        with patch.dict(self.scope, boot_seconds=self.clock):
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: claim(self.db, "same-boot", 300), range(8)))
        self.assertEqual(results.count(0.0), 1)
        self.assertTrue(all(value in (0.0, 300.0) for value in results))

    def test_reboot_waits_until_minimum_boot_age(self):
        claim = exported["claim_awekas_request"]
        with patch.dict(self.scope, boot_seconds=self.clock):
            self.assertEqual(claim(self.db, "old-boot", 300), 0.0)
            self.clock.return_value = 42.0
            self.assertEqual(claim(self.db, "new-boot", 300), 258.0)
            self.clock.return_value = 300.0
            self.assertEqual(claim(self.db, "new-boot", 300), 0.0)

    def test_database_failure_does_not_send(self):
        transport = Mock()
        thread = SimpleNamespace(protocol_name="AWEKAS", post_interval=300, lastpost=1000,
                                 post_with_retries=Mock(), post_request=transport)
        cls = exported["PacedAWEKAS"]
        service = cls(None, {"thread": thread})
        service.state_path = self.db / "missing"
        with patch.dict(self.scope, boot_seconds=self.clock, BOOT_ID_PATH=self.boot):
            with self.assertRaisesRegex(FailedPost, "Could not record"):
                thread.post_request(object())
        transport.assert_not_called()

    def test_registry_uses_original_upload_and_archive_gate(self):
        thread = self.candidate("StationRegistry")
        self.assertEqual(thread.post_request(object()), 200)
        thread.post_with_retries(object())
        with self.assertRaises(AbortedPost):
            thread.post_with_retries(object())
        with sqlite3.connect(self.db) as database:
            self.assertEqual(database.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                             [("publisher_posts",)])


if __name__ == "__main__":
    unittest.main()

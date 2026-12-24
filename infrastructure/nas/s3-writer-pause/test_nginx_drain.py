import copy
import unittest

import nginx_drain


class NginxDrainTest(unittest.TestCase):
    def setUp(self):
        self.before = {
            "master": {"boot_id": "boot-a", "container_id": "a" * 64, "pid": 42, "start_ticks": 10},
            "workers": [{"pid": 43, "start_ticks": 12, "retiring": False}],
            "config_sha256": "b" * 64,
            "upstream_connections": 1,
        }
        self.after = copy.deepcopy(self.before)
        self.after["workers"][0]["start_ticks"] = 24
        self.after["config_sha256"] = "c" * 64
        self.after["upstream_connections"] = 0

    def check(self):
        return nginx_drain.gate(self.before, self.after, "c" * 64)

    def test_new_generation_including_reused_pid_passes(self):
        self.assertIsNone(self.check())

    def test_original_worker_blocks_drain(self):
        self.after["workers"].append(self.before["workers"][0])
        self.assertIn("pre-reload", self.check())

    def test_retiring_worker_blocks_drain(self):
        self.after["workers"][0]["retiring"] = True
        self.assertIn("retiring", self.check())

    def test_old_boot_is_rejected(self):
        self.before["master"]["boot_id"] = "boot-b"
        self.assertIn("master changed", self.check())

    def test_original_and_fenced_configuration_must_differ(self):
        self.before["config_sha256"] = self.after["config_sha256"]
        self.assertIn("pre-reload configuration", self.check())

    def test_mounted_configuration_must_match_reviewed_fence(self):
        self.after["config_sha256"] = "d" * 64
        self.assertIn("mounted configuration", self.check())

    def test_connection_blocks_drain(self):
        self.after["upstream_connections"] = 1
        self.assertIn("TCP connections", self.check())

    def test_malformed_and_duplicate_worker_identity_fail_closed(self):
        self.before["workers"].append(self.before["workers"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.check()
        self.before["workers"] = [{"pid": True, "start_ticks": 12, "retiring": False}]
        with self.assertRaisesRegex(ValueError, "invalid saved worker identity"):
            self.check()

    def test_empty_current_generation_blocks_drain(self):
        self.after["workers"] = []
        self.assertIn("current worker inventory", self.check())


class SocketTableTest(unittest.TestCase):
    def test_counts_inflight_s3_and_console_sockets_in_both_families(self):
        ipv4 = """sl local_address rem_address st
           0: 0100007F:A403 0200007F:2328 01
           1: 0100007F:A403 0200007F:2329 06
           2: 0100007F:A403 0200007F:01BB 01
        """
        ipv6 = """sl local_address remote_address st
           0: 00000000000000000000000001000000:A403 00000000000000000000000002000000:2329 04
        """
        self.assertEqual(nginx_drain.upstream_count([ipv4.rstrip(), ipv6.rstrip()]), 2)

    def test_malformed_endpoint_and_table_are_refused(self):
        with self.assertRaisesRegex(ValueError, "socket table"):
            nginx_drain.upstream_count(["unrecognized header"])
        with self.assertRaisesRegex(ValueError, "remote endpoint"):
            nginx_drain.upstream_count(["sl local_address rem_address st\n0: 0100007F:A403 ?:2328 01"])


if __name__ == "__main__":
    unittest.main()

from ipaddress import ip_address
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import minio_direct_clients as direct


class DirectClientTest(unittest.TestCase):
    def test_keeps_proxy_and_unknown_inflight_connections(self):
        ipv4 = """sl local_address rem_address st
        0: 0100007F:2328 0300007F:A403 01
        1: 0100007F:2329 0400007F:A403 04
        2: 0100007F:2328 0400007F:A403 06
        3: 0100007F:2328 0500007F:A403 01
        4: 0100007F:01BB 0400007F:A403 01
        """
        ipv6 = """sl local_address remote_address st
        0: 00000000000000000000000001000000:2328 0000000000000000FFFF00000300007F:A403 01
        """
        counts = direct.count_clients(
            [ipv4.rstrip(), ipv6.rstrip()], {ip_address("127.0.0.5")}, {ip_address("127.0.0.3")}
        )
        self.assertEqual(counts, {"proxy": 2, "direct": 1})

    def test_rejects_malformed_observation(self):
        for table in ("bad header", "sl local_address rem_address st\n0: 0100007F:2328 ?:A403 01"):
            with self.subTest(table=table), self.assertRaises(direct.ObservationError):
                direct.count_clients([table], set(), set())

    def containers(self):
        return [
            [
                f"/{name}", str(index), direct.IMAGE,
                {"Pid": index + 10, "Running": True, "Health": {"Status": "healthy"}},
                {"Networks": {"source": {"NetworkID": "bridge-id", "IPAddress": f"192.0.2.{index + 1}"}}},
                {},
            ]
            for index, name in enumerate(direct.NAMES)
        ]

    def test_rejects_backend_publications(self):
        containers = self.containers()
        containers[0][-1] = {"9000/tcp": [{"HostPort": "9000"}]}
        lines = "\n".join(map(json.dumps, containers))
        with patch.object(direct, "docker", return_value=lines), self.assertRaisesRegex(
            direct.ObservationError, "publishes a host port"
        ):
            direct.topology()

    def test_rejects_unrelated_bridge_members(self):
        containers = self.containers()
        lines = "\n".join(map(json.dumps, containers))
        neighbors = {str(index): {} for index in range(len(containers))}
        neighbors["unrelated-container"] = {}
        network = json.dumps([{"Id": "bridge-id", "Driver": "bridge", "Containers": neighbors}])

        def fake_path(name):
            pid = int(name.split("/")[2])
            return SimpleNamespace(stat=lambda: SimpleNamespace(st_ino=pid))

        with (
            patch.object(direct, "docker", side_effect=[lines, network]),
            patch.object(direct, "Path", side_effect=fake_path),
            self.assertRaisesRegex(direct.ObservationError, "unexpected members"),
        ):
            direct.topology()

    def test_default_gate_and_report_only_mode(self):
        with patch.object(direct, "observe", return_value={"proxy": 0, "direct": 1}):
            for argv, result in ((["minio_direct_clients.py"], 1), (["minio_direct_clients.py", "--observe"], 0)):
                with self.subTest(argv=argv), patch.object(direct.sys, "argv", argv), patch("builtins.print"):
                    self.assertEqual(direct.main(), result)
        with (
            patch.object(direct, "observe", return_value={"proxy": 0, "direct": 0}),
            patch.object(direct.sys, "argv", ["minio_direct_clients.py"]),
            patch("builtins.print"),
        ):
            self.assertEqual(direct.main(), 0)


if __name__ == "__main__":
    unittest.main()

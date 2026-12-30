"""Check that the YAMS reporter preserves safe evidence during an outage."""

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from runpy import run_path
import subprocess
import sys
import unittest
from unittest.mock import patch


REPORTER = Path(__file__).resolve().parents[1] / "files" / "homelab-yams-vpn-health.py"
HEALTHY = {"up": 1, "tunnel_healthy": 1, "matched_members": 3}
UNHEALTHY = {"up": 0, "tunnel_healthy": 0, "matched_members": 0}


class VPNHealthTest(unittest.TestCase):
    def setUp(self):
        self.main = run_path(str(REPORTER))["main"]
        self.namespace = self.main.__globals__

    def test_unhealthy_report_keeps_exit_and_restart_context_and_redacts_error(self):
        inspection = subprocess.CompletedProcess(
            [], 0, stdout='false\tfalse\t2\t1\t"mount failed at /private/fixture-secret"\n',
        )
        metric = subprocess.CompletedProcess([], 0, stdout="204")
        output = io.StringIO()
        with (
            patch.dict(self.namespace, {"sample": lambda: UNHEALTHY}),
            patch.object(sys, "argv", [str(REPORTER)]),
            patch.object(subprocess, "run", side_effect=[inspection, metric]) as runner,
            redirect_stdout(output),
        ):
            self.assertEqual(self.main(), 0)
        line = output.getvalue().strip()
        self.assertTrue(line.startswith("YAMS VPN unhealthy "))
        self.assertNotIn("fixture-secret", line)
        self.assertEqual(json.loads(line.removeprefix("YAMS VPN unhealthy ")), {
            "health": UNHEALTHY,
            "engine": {"state": "stopped", "exit_code": 2, "restart_count": 1,
                       "error_class": "mount_or_storage"},
        })
        self.assertEqual(runner.call_args_list[0].args[0][-1], "gluetun")
        self.assertIn("up=0i,tunnel_healthy=0i,matched_members=0i", runner.call_args.kwargs["input"])

    def test_inspection_timeout_does_not_block_failure_metrics(self):
        timeout = subprocess.TimeoutExpired("podman inspect", 4, output="private fixture data")
        metric = subprocess.CompletedProcess([], 0, stdout="204")
        output = io.StringIO()
        with (
            patch.dict(self.namespace, {"sample": lambda: UNHEALTHY}),
            patch.object(sys, "argv", [str(REPORTER)]),
            patch.object(subprocess, "run", side_effect=[timeout, metric]) as runner,
            redirect_stdout(output),
        ):
            self.assertEqual(self.main(), 0)
        self.assertIn('"engine": {"state": "unavailable"}', output.getvalue())
        self.assertNotIn("private fixture data", output.getvalue())
        self.assertEqual(runner.call_count, 2)

    def test_healthy_cadence_does_not_run_an_additional_inspection(self):
        metric = subprocess.CompletedProcess([], 0, stdout="204")
        output = io.StringIO()
        with (
            patch.dict(self.namespace, {"sample": lambda: HEALTHY}),
            patch.object(sys, "argv", [str(REPORTER)]),
            patch.object(subprocess, "run", return_value=metric) as runner,
            redirect_stdout(output),
        ):
            self.assertEqual(self.main(), 0)
        self.assertEqual(output.getvalue(), "")
        runner.assert_called_once()
        self.assertIn("up=1i,tunnel_healthy=1i,matched_members=3i", runner.call_args.kwargs["input"])

    def test_probe_only_preserves_the_existing_json_and_does_not_write(self):
        output = io.StringIO()
        with (
            patch.dict(self.namespace, {"sample": lambda: UNHEALTHY}),
            patch.object(sys, "argv", [str(REPORTER), "--probe-only"]),
            patch.object(subprocess, "run") as runner,
            redirect_stdout(output),
        ):
            self.assertEqual(self.main(), 1)
        self.assertEqual(json.loads(output.getvalue()), UNHEALTHY)
        runner.assert_not_called()


if __name__ == "__main__":
    unittest.main()

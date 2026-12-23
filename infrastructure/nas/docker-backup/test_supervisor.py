import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import handoff
import run


EPOCH = datetime(2026, 12, 22, tzinfo=timezone(timedelta(hours=-6)))
START = 'Synology1 img_backup[1498]: Cloud Backup Task has been started: task_ID: 14'
SNAPSHOT = 'Synology1 img_backup[1498]: take share [{share}] backup snapshot [{path}]'


class Worker:
    pid = 1498

    def __init__(self, dsm, finished_after, exitcode):
        self.dsm = dsm
        self.finish = dsm.clock() + finished_after
        self.exitcode = exitcode
        self.returncode = None

    def poll(self):
        if self.dsm.clock() >= self.finish:
            self.returncode = self.exitcode
        return self.returncode


class FakeDSM:
    def __init__(self, mode="success"):
        self.mode = mode
        self.seconds = 0
        self.events = []
        self.states = {n: (n, True, "original", "healthy") for n in run.COHORT}
        self.worker = None
        self.spawn = None
        self.have_log = False
        self.have_success = False
        self.did_fail_start = False
        self.did_resume_loop = False

    def clock(self):
        return self.seconds

    def wall(self):
        return EPOCH + timedelta(seconds=self.seconds)

    def pause(self, seconds):
        self.seconds += seconds

    def check_cancelled(self):
        if self.mode == "interrupted" and self.worker is not None:
            raise InterruptedError("simulated TERM")

    def docker_state(self, deadline=None):
        if self.mode == "replace_member" and self.worker is not None:
            self.states[run.NODES[0]] = ("foreign", True, "other", "healthy")
        return dict(self.states)

    def dockerd(self):
        return True

    def active_backup(self):
        return [7000] if self.mode == "busy" else []

    def compose_loop(self):
        if self.mode == "loop":
            return [4010]
        if self.mode == "resumed_loop" and self.worker is not None and not self.did_resume_loop:
            self.did_resume_loop = True
            return [4010]
        return []

    def parents(self):
        return {share: "source-" + share for share in handoff.SHARES}

    def stop(self, ids, grace, budget):
        self.events.append(("stop", tuple(ids), self.seconds, budget))
        self.pause(2)
        for cid in ids:
            self.states[cid] = (cid, False, "original", "unhealthy")
            if self.mode == "partial_stop" and cid in run.NODES:
                raise subprocess.CalledProcessError(1, ["docker", "stop"])
        if self.mode == "stop_timeout":
            self.pause(budget - 2)
            raise subprocess.TimeoutExpired(["docker", "stop"], budget)

    def launch(self):
        self.events.append(("backup", self.seconds))
        self.spawn = self.wall()
        finish = 0 if self.mode == "early_exit" else 140
        self.worker = Worker(self, finish, 1 if self.mode == "native_failure" else 0)
        return self.worker

    def start(self, ids):
        self.events.append(("start", tuple(ids), self.seconds))
        if self.mode == "retry_start" and not self.did_fail_start:
            self.did_fail_start = True
            raise subprocess.CalledProcessError(1, ["docker", "start"])
        for cid in ids:
            if self.mode == "unhealthy" and cid == run.NODES[0]:
                continue
            self.states[cid] = (cid, True, "restarted", "healthy")

    def inspect_snapshot(self, path, deadline):
        if self.mode == "slow_snapshot_probe":
            self.seconds = deadline
            raise subprocess.TimeoutExpired(["btrfs", "subvolume", "show"], 5)
        share = path.parent.name
        meta = dict(UUID="snap-" + share, **{"Parent UUID": self.parents()[share],
                    "Creation time": self.spawn.strftime("%Y-%m-%d %H:%M:%S %z")})
        if self.mode == "old_snapshot":
            meta["Creation time"] = (self.spawn - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S %z")
        if self.mode == "wrong_parent":
            meta["Parent UUID"] = "unrelated"
        return meta, self.mode != "writable"

    @contextlib.contextmanager
    def logs(self):
        yield type("Tail", (), {"read": lambda _: self.snapshot_lines()})()

    def snapshot_lines(self):
        if self.mode == "no_snapshot" or self.have_log:
            return []
        self.have_log = True
        prefix = self.wall().isoformat() + " "
        records = [prefix + START]
        for share in handoff.SHARES:
            path = "/volume1/@sharesnap/" + share + "/GMT-06-2026.12.22-00.00.20"
            records.append(prefix + SNAPSHOT.format(share=share, path=path))
        if self.mode == "foreign_worker":
            records[1] = records[1].replace("[1498]", "[1499]")
        return records

    @contextlib.contextmanager
    def completion_log(self):
        yield type("Tail", (), {"read": lambda _: self.terminal_lines()})()

    def terminal_lines(self):
        if self.worker is None or self.worker.poll() is None or self.have_success:
            return []
        self.have_success = True
        name = "A different backup" if self.mode == "wrong_terminal" else "Volume1 - Docker"
        return [self.wall().strftime("info\t%Y/%m/%d %H:%M:%S\t") +
                "SYSTEM:\t[Amazon S3][" + name + "] Backup task finished successfully."]

    def backup_version(self):
        if self.worker is not None and self.worker.poll() == 0 and self.mode != "unchanged_version":
            return 1435, "done", "0"
        return 1434, "done", "0"


class SupervisorTest(unittest.TestCase):
    def run_case(self, mode):
        ops = FakeDSM(mode)
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(io.StringIO()):
            receipt = Path(root) / "last.json"
            code = run.run_selective(ops, receipt)
            report = json.loads(receipt.read_text())
        return code, report, ops

    def test_handoff_restarts_before_upload_finishes(self):
        code, report, ops = self.run_case("success")
        self.assertEqual(code, 0)
        self.assertEqual(report["backup_version"], 1435)
        self.assertTrue(report["healthy_within_target"])
        self.assertEqual([e[:2] for e in ops.events if e[0] != "backup"],
                         [("stop", run.INGRESS), ("stop", run.NODES),
                          ("start", run.NODES), ("start", run.INGRESS)])
        self.assertLess(report["first_start_request_after_seconds"], 120)
        self.assertGreater(ops.seconds, ops.events[-1][2])

    def test_missing_or_wrong_worker_restarts_at_deadline(self):
        for mode in ("no_snapshot", "foreign_worker", "slow_snapshot_probe"):
            with self.subTest(mode=mode):
                code, report, _ = self.run_case(mode)
                self.assertEqual((code, report["status"]), (2, "snapshot_deadline"))
                self.assertEqual(report["recovery_started_after_seconds"], 120)
                self.assertEqual(report["first_start_request_after_seconds"], 120)
                self.assertTrue(report["healthy_within_target"])

    def test_invalid_snapshots_restart_without_declaring_success(self):
        for mode in ("writable", "wrong_parent", "old_snapshot"):
            with self.subTest(mode=mode):
                code, report, _ = self.run_case(mode)
                self.assertEqual((code, report["status"]), (2, "handoff_failed"))
                self.assertTrue(report["healthy_within_target"])
                self.assertNotIn("snapshots", report)

    def test_active_backup_and_active_compose_loop_refuse_stops(self):
        for mode in ("busy", "loop"):
            with self.subTest(mode=mode):
                code, report, ops = self.run_case(mode)
                self.assertEqual((code, report["status"]), (1, "preflight_failed"))
                self.assertEqual(ops.events, [])

    def test_partial_stop_restores_all_affected_originals(self):
        for mode in ("partial_stop", "stop_timeout"):
            with self.subTest(mode=mode):
                code, report, ops = self.run_case(mode)
                self.assertEqual(code, 1)
                self.assertTrue(report["healthy_within_target"])
                self.assertTrue(all(entry[1] for entry in ops.states.values()))
                self.assertNotIn("backup", [e[0] for e in ops.events])

    def test_worker_ends_early_and_compose_resume_both_restore(self):
        for mode in ("early_exit", "resumed_loop", "interrupted"):
            with self.subTest(mode=mode):
                code, report, _ = self.run_case(mode)
                self.assertNotEqual(code, 0)
                self.assertTrue(report["healthy_within_target"])
                self.assertNotIn("snapshots", report)

    def test_start_is_retried_before_ingress_serves(self):
        code, report, ops = self.run_case("retry_start")
        groups = [e[1] for e in ops.events if e[0] == "start"]
        self.assertEqual(groups, [run.NODES, run.NODES, run.INGRESS])
        self.assertEqual(code, 0)
        self.assertTrue(report["healthy_within_target"])

    def test_recovery_refuses_to_start_replacement_and_reports_failure(self):
        for mode in ("unhealthy", "replace_member"):
            with self.subTest(mode=mode):
                code, report, ops = self.run_case(mode)
                self.assertEqual((code, report["status"]), (1, "recovery_failed"))
                self.assertFalse(any("foreign" in event[1] for event in ops.events if event[0] == "start"))

    def test_requires_exact_success_log_and_new_backup_version(self):
        for mode in ("native_failure", "wrong_terminal", "unchanged_version"):
            with self.subTest(mode=mode):
                code, report, _ = self.run_case(mode)
                self.assertEqual((code, report["status"]), (1, "backup_failed"))
                self.assertTrue(report["healthy_within_target"])

    def test_legacy_script_is_validated_and_rollback_only_changes_mode(self):
        config = run.load_config(run.HERE / "config.json")
        run.validate_legacy(config)
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(io.StringIO()):
            path = Path(root) / "config.json"
            run.atomic_json(path, dict(config, mode="selective"))
            argv = ["run.py", "--config", str(path), "--rollback"]
            with patch("sys.argv", argv), patch.object(run, "task_script", return_value=run.LEGACY.read_bytes()):
                self.assertEqual(run.main(), 0)
                self.assertEqual(run.load_config(path)["mode"], "selective")
            with patch("sys.argv", argv + ["--apply"]), patch.object(run, "guarded_file"), patch.object(run.os, "geteuid", return_value=0):
                self.assertEqual(run.main(), 0)
                self.assertEqual(run.load_config(path), config)
            run.atomic_json(path, dict(config, mode="selective", legacy_sha256="0" * 64))
            with patch("sys.argv", argv + ["--apply"]), patch.object(run, "guarded_file"), patch.object(run.os, "geteuid", return_value=0):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    run.main()
                self.assertEqual(run.load_config(path)["mode"], "selective")

    def test_tail_rotation_and_partial_line(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "hyperbackup.log"
            path.write_text("stale\n")
            with handoff.LogTail(path) as tail:
                with path.open("a") as out:
                    out.write("before rotation\n")
                path.rename(path.with_suffix(".old"))
                path.write_text("after")
                self.assertEqual(tail.read(), ["before rotation"])
                self.assertEqual(tail.read(), [])
                with path.open("a") as out:
                    out.write(" rotation\n")
                self.assertEqual(tail.read(), ["after rotation"])


if __name__ == "__main__":
    unittest.main()

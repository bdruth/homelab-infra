#!/usr/bin/env python3
"""Task 19 supervisor for Synology. The default invocation is a read-only plan."""
import argparse
import configparser
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

from handoff import Handoff, LogTail, SHARES

HERE = Path(__file__).resolve().parent
CONFIG = Path("/usr/local/etc/homelab-docker-backup.json")
RECEIPT = Path("/var/lib/homelab-docker-backup/last.json")
LEGACY = HERE / "legacy-task19.sh"
TASK = Path("/usr/syno/etc/synoschedule.d/root/19.task")
LOCK = Path("/run/homelab-task14-supervisor.lock")
DOCKER = "/var/packages/ContainerManager/target/usr/bin/docker"
BTRFS = "/sbin/btrfs"
SYSTEMCTL = "/usr/bin/systemctl"
UNIT = "pkg-ContainerManager-dockerd.service"
PROJECT = "/volume1/docker/compose/minio-s3"
BACKUP = "/var/packages/HyperBackup/target/bin/img_backup"
HYPER_BACKUP_PROGRAMS = {b"img_backup", b"synoimgbkptool"}
REQUIRED_BACKUP_TASKS = ("task_14", "task_18", "task_20")
COMMAND = (BACKUP, "-B", "-w", "-k", "14")
LOG_ROOT = Path("/var/packages/HyperBackup/var/log")
NATIVE_STATUS = Path("/volume1/@appdata/HyperBackup/last_result/backup.last")
INGRESS = ("minio-s3-nginx-1",)
NODES = tuple("minio-s3-minio%d-1" % n for n in range(1, 5))
COHORT = INGRESS + NODES
SNAPSHOT_LIMIT = 120
HEALTH_LIMIT = 180
QUIET_SECONDS = 105


def now():
    return datetime.now().astimezone()


def command(*argv, timeout=10):
    return subprocess.run(argv, timeout=timeout, check=True, capture_output=True, text=True,
                          env={**os.environ, "LC_ALL": "C"}).stdout.strip()


def time_budget(deadline, limit):
    if deadline is None:
        return limit
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Snapshot handoff deadline reached")
    return min(limit, remaining)


def task_script():
    line = next(line for line in TASK.read_text().splitlines()
                if line.partition("=")[0].strip() == "app args")
    raw = line.partition("=")[2].strip()
    try:
        args = json.loads(raw)
    except json.JSONDecodeError:
        args = json.loads(raw.replace("\\\\", "\\"))
    return args["script"].encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_config(path):
    cfg = json.loads(path.read_text())
    if (set(cfg) != {"mode", "legacy_sha256"} or cfg["mode"] not in ("legacy", "selective")
            or not isinstance(cfg["legacy_sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", cfg["legacy_sha256"])):
        raise ValueError("Invalid supervisor configuration")
    return cfg


def validate_legacy(cfg):
    if digest(LEGACY.read_bytes()) != cfg["legacy_sha256"]:
        raise ValueError("Legacy Task 19 script checksum mismatch")
    command("/bin/bash", "-n", str(LEGACY))


def atomic_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        try:
            json.dump(data, out, indent=2, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


@contextmanager
def lock(path):
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def guarded_file(path):
    info = path.lstat()
    parent = path.parent.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
            or parent.st_uid != 0 or parent.st_mode & 0o022):
        raise ValueError("Apply requires a root-owned file and directory without group/world write access: " + str(path))


def native_backup_status():
    config = configparser.ConfigParser(interpolation=None)
    try:
        if not config.read(NATIVE_STATUS):
            raise RuntimeError("Hyper Backup result file is unavailable")
    except configparser.Error as error:
        raise RuntimeError("Hyper Backup result file has invalid format") from error
    return config


def backup_version():
    row = native_backup_status()["task_14"]
    return int(row["last_backup_success_version"].strip(' "')), row["result"].strip(' "'), row["error_code"].strip(' "')


def proc_args(path):
    return (path / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")


def hyper_backup_worker_task(args):
    if not args or args[0].rsplit(b"/", 1)[-1] not in HYPER_BACKUP_PROGRAMS:
        return None

    selectors = []
    for index, arg in enumerate(args[1:], 1):
        if arg == b"-k":
            selectors.append(args[index + 1] if index + 1 < len(args) else b"")
        elif re.fullmatch(rb"-k[0-9]+", arg):
            selectors.append(arg[2:])
    if len(selectors) != 1 or not selectors[0].isdigit():
        return "unkeyed"
    return "task_" + selectors[0].decode("ascii")


def backup_workers():
    workers = {}
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            task = hyper_backup_worker_task(proc_args(path))
        except OSError:
            continue
        if task is not None:
            workers.setdefault(task, []).append(int(path.name))
    return {task: sorted(pids) for task, pids in workers.items()}


def backup_activity(required_tasks=REQUIRED_BACKUP_TASKS):
    config = native_backup_status()
    states = {name: config[name].get("result", "").strip(' "') or "missing"
              for name in config.sections() if re.fullmatch(r"task_\d+", name)}
    for task in required_tasks:
        states.setdefault(task, "missing")
    nonterminal = {task: state for task, state in states.items() if state not in ("done", "failed")}
    workers = backup_workers()
    return {"idle": not (workers or nonterminal), "workers": workers, "nonterminal": nonterminal}


def active_backup():
    return backup_workers().get("task_14", [])


def compose_loop():
    found = []
    for path in Path("/proc").glob("[0-9]*"):
        try:
            args = proc_args(path)
            exe = args[0].rsplit(b"/", 1)[-1]
            if exe not in (b"sleep", b"docker", b"docker-compose"):
                continue
            matching = os.readlink(path / "cwd") == PROJECT
            if not matching:
                matching = any(arg == os.fsencode(PROJECT) for arg in args[1:])
            if matching:
                found.append(int(path.name))
        except (OSError, IndexError):
            continue
    return sorted(found)


class DSM:
    clock = staticmethod(time.monotonic)
    wall = staticmethod(now)
    pause = staticmethod(time.sleep)

    def __init__(self, cancelled):
        self.cancelled = cancelled

    def check_cancelled(self):
        if self.cancelled():
            raise InterruptedError("Supervisor interrupted")

    @staticmethod
    def dockerd():
        return command(SYSTEMCTL, "is-active", UNIT) == "active"

    @staticmethod
    def docker_state(deadline=None):
        records = json.loads(command(DOCKER, "inspect", *COHORT, timeout=time_budget(deadline, 10)))
        if len(records) != len(COHORT):
            raise RuntimeError("Incomplete MinIO container cohort")
        found = {}
        for row in records:
            name = row["Name"].lstrip("/")
            if name not in COHORT or name in found or row["Config"]["Labels"].get("com.docker.compose.project") != "minio-s3":
                raise RuntimeError("Unexpected container in the MinIO stop set")
            state = row["State"]
            found[name] = (row["Id"], state["Running"], state["StartedAt"], state["Health"]["Status"])
        return found

    @staticmethod
    def subvolume(path, deadline=None):
        text = command(BTRFS, "subvolume", "show", str(path), timeout=time_budget(deadline, 6))
        return {k.strip(): v.strip() for k, sep, v in (line.partition(":") for line in text.splitlines()) if sep}

    @classmethod
    def inspect_snapshot(cls, path, deadline):
        if path.resolve(strict=True) != path:
            raise RuntimeError("Snapshot path resolves outside the exact logged path")
        fields = cls.subvolume(path, deadline)
        readonly = command(BTRFS, "property", "get", "-ts", str(path), "ro",
                           timeout=time_budget(deadline, 6)) == "ro=true"
        return fields, readonly

    @classmethod
    def parents(cls):
        return {share: cls.subvolume(Path("/volume1") / share)["UUID"] for share in SHARES}

    @staticmethod
    def backup_activity():
        return backup_activity()

    @staticmethod
    def compose_loop():
        return compose_loop()

    @staticmethod
    def stop(ids, grace, budget):
        command(DOCKER, "stop", "-t", str(grace), *ids, timeout=budget)

    @staticmethod
    def start(ids):
        command(DOCKER, "start", *ids, timeout=8)

    @staticmethod
    def launch():
        return subprocess.Popen(COMMAND, start_new_session=True)

    @staticmethod
    def logs():
        return LogTail(LOG_ROOT / "hyperbackup.log")

    @staticmethod
    def completion_log():
        return LogTail(LOG_ROOT / "synolog" / "synobackup.log")

    @staticmethod
    def backup_version():
        return backup_version()


def original_generation(actual, original, stopped):
    for name, (cid, running, started, _) in actual.items():
        if cid != original[name][0] or started != original[name][2] or running != (name not in stopped):
            raise RuntimeError("MinIO cohort changed during the snapshot handoff: " + name)


def require_idle_backup(ops):
    activity = ops.backup_activity()
    if not activity["idle"]:
        raise RuntimeError("Hyper Backup is busy or its state is unknown: " + json.dumps(activity, sort_keys=True))


def preflight(ops):
    require_idle_backup(ops)
    if not ops.dockerd():
        raise RuntimeError("Docker is unavailable")
    baseline = ops.docker_state()
    if any(not running or health != "healthy" for _, running, _, health in baseline.values()):
        raise RuntimeError("MinIO cohort must be running and healthy")
    return baseline


def observe_quiet_loop(ops, baseline):
    deadline = ops.clock() + QUIET_SECONDS
    while True:
        ops.check_cancelled()
        if ops.compose_loop():
            raise RuntimeError("The MinIO Compose restart loop is active")
        if ops.clock() >= deadline:
            break
        ops.pause(min(3, max(0, deadline - ops.clock())))
    original_generation(preflight(ops), baseline, ())


def restore(ops, original, touched, t0, report):
    # Keep retrying briefly even if the health target has already been missed.
    target = t0 + HEALTH_LIMIT
    end = max(target + 10, ops.clock() + 25)

    def request_start(ids):
        report.setdefault("first_start_request_after_seconds", round(ops.clock() - t0, 3))
        ops.start(ids)

    while True:
        try:
            state = ops.docker_state()
        except (OSError, RuntimeError, KeyError, subprocess.SubprocessError):
            state = None
        if state is not None:
            for group in (NODES, INGRESS):
                if (group == INGRESS and ops.clock() < target
                        and any(n in touched and not state[n][1] for n in NODES)):
                    continue
                to_start = [original[n][0] for n in group if n in touched
                            and state[n][0] == original[n][0] and not state[n][1]]
                if to_start:
                    try:
                        request_start(to_start)
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        pass
            if all(state[n][0] == original[n][0] and state[n][1] and state[n][3] == "healthy"
                   for n in touched):
                return ops.clock() <= target
        else:
            # If inspection is unavailable, request start for the recorded IDs anyway.
            for group in (NODES, INGRESS):
                ids = [original[n][0] for n in group if n in touched]
                if ids:
                    try:
                        request_start(ids)
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        break
        if ops.clock() >= end:
            raise RuntimeError("Could not verify recovery of the original MinIO containers")
        ops.pause(2)


def quiesce_and_prove(ops, original, touched, launched, snapshot_log, parents, deadline):
    stopped = set()
    for group, grace in ((INGRESS, 15), (NODES, 25)):
        ops.check_cancelled()
        require_idle_backup(ops)
        loop = ops.compose_loop()
        remaining = deadline - ops.clock()
        if loop or remaining <= grace + 5:
            raise RuntimeError("Compose loop active or insufficient time to safely stop MinIO")
        touched.update(group)
        ops.stop([original[n][0] for n in group], grace, min(remaining, grace + 8))
        stopped.update(group)
        original_generation(ops.docker_state(deadline), original, stopped)

    ops.check_cancelled()
    require_idle_backup(ops)
    if ops.compose_loop() or ops.clock() >= deadline:
        raise RuntimeError("The Compose loop resumed or the snapshot window expired")
    start = ops.wall()
    worker = ops.launch()
    launched.append((worker, start))
    handoff = Handoff(worker.pid, start, parents)
    while ops.clock() < deadline:
        ops.check_cancelled()
        if worker.poll() is not None:
            raise RuntimeError("Task 14 exited before snapshot confirmation")
        if ops.compose_loop():
            raise RuntimeError("MinIO Compose loop resumed during snapshot handoff")
        original_generation(ops.docker_state(deadline), original, stopped)
        lines = snapshot_log.read()
        handoff.receive(lines, ops.wall())
        proof = handoff.verify(lambda path: ops.inspect_snapshot(path, deadline))
        if proof is not None:
            original_generation(ops.docker_state(deadline), original, stopped)
            if worker.poll() is None and ops.clock() < deadline:
                return proof
            break
        ops.pause(min(1, max(0, deadline - ops.clock())))
    return None


def completion_seen(lines, start):
    for line in lines:
        if "[Volume1 - Docker] Backup task finished successfully." not in line:
            continue
        match = re.match(r"^\w+\t(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d)\t", line)
        if match and datetime.strptime(match[1], "%Y/%m/%d %H:%M:%S") >= start.replace(tzinfo=None, microsecond=0):
            return True
    return False


def complete_backup(ops, worker, start, version, tail):
    published = False
    terminal_by = None
    while True:
        ops.check_cancelled()
        published |= completion_seen(tail.read(), start)
        if worker.poll() is not None:
            if worker.returncode != 0:
                break
            if published:
                try:
                    final, result, error = ops.backup_version()
                except (OSError, RuntimeError, KeyError, ValueError):
                    pass
                else:
                    if final > version and result in ("done", "version_deleting") and error == "0":
                        return final, result
            if terminal_by is None:
                terminal_by = ops.clock() + 15
            if ops.clock() >= terminal_by:
                break
        ops.pause(2)
    raise RuntimeError("Task 14 did not report a successful new backup version")


def run_selective(ops, receipt):
    report = {"mode": "selective", "status": "preflight_failed"}
    touched, launched = set(), []
    try:
        original = preflight(ops)
        observe_quiet_loop(ops, original)
        version, _, _ = ops.backup_version()
        parents = ops.parents()
        with ops.logs() as snapshots, ops.completion_log() as completion:
            t0 = ops.clock()
            handoff_started = ops.wall().isoformat()
            report["status"] = "handoff_failed"
            try:
                proof = quiesce_and_prove(ops, original, touched, launched, snapshots, parents, t0 + SNAPSHOT_LIMIT)
                if proof is None:
                    report.update(status="snapshot_deadline", warning="Snapshot proof arrived outside the handoff window")
                else:
                    report.update(status="snapshot_verified", snapshots=proof)
            except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as exc:
                report["warning"] = str(exc)
                if ops.clock() >= t0 + SNAPSHOT_LIMIT:
                    report["status"] = "snapshot_deadline"
            finally:
                if touched:
                    report["stop_requested"] = handoff_started
                    report["recovery_started_after_seconds"] = round(ops.clock() - t0, 3)
                    try:
                        report["healthy_within_target"] = restore(ops, original, touched, t0, report)
                        report["healthy_after_seconds"] = round(ops.clock() - t0, 3)
                    except RuntimeError:
                        report["status"] = "recovery_failed"
                        raise

            ops.check_cancelled()
            if launched:
                worker, start = launched[0]
                report["backup_pid"] = worker.pid
                try:
                    report["backup_version"], report["backup_result"] = complete_backup(
                        ops, worker, start, version, completion,
                    )
                except RuntimeError:
                    report["status"] = "backup_failed"
                    raise
            if report["status"] == "snapshot_verified" and report.get("healthy_within_target"):
                report["status"] = "success"
                return 0
            if report["status"] == "snapshot_verified":
                report["status"] = "health_deadline"
            return 2 if launched else 1
    except InterruptedError as exc:
        report.update(status="interrupted", error=str(exc))
        return 1
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        return 1
    finally:
        report["finished"] = ops.wall().isoformat()
        atomic_json(receipt, report)
        print(json.dumps(report, sort_keys=True), flush=True)


def show_plan(cfg, ops, rollback):
    payload = {"mode": "legacy" if rollback else cfg["mode"], "dry_run": True,
               "current_task19_is_original": digest(task_script()) == cfg["legacy_sha256"]}
    if payload["mode"] == "legacy":
        payload["command"] = ["/bin/bash", str(LEGACY)]
    else:
        activity = ops.backup_activity()
        payload.update(active_task14_pids=activity["workers"].get("task_14", []),
                       hyper_backup_admission=activity, backup=list(COMMAND),
                       snapshot_deadline_seconds=SNAPSHOT_LIMIT, healthy_target_seconds=HEALTH_LIMIT)
        if activity["idle"]:
            baseline = ops.docker_state()
            payload.update(dockerd_active=ops.dockerd(), cohort=baseline,
                           active_minio_compose_pids=ops.compose_loop(), source_uuids=ops.parents(),
                           stop=[[DOCKER, "stop", "-t", str(grace), *[baseline[n][0] for n in group]]
                                 for group, grace in ((INGRESS, 15), (NODES, 25))],
                           recover=[[DOCKER, "start", *[baseline[n][0] for n in group]]
                                    for group in (NODES, INGRESS)])
    print(json.dumps(payload, indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--receipt", type=Path, default=RECEIPT)
    parser.add_argument("--apply", action="store_true", help="Enable changes")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan (default)")
    parser.add_argument("--rollback", action="store_true", help="Select the original Task 19 command")
    opt = parser.parse_args()
    if opt.apply and opt.dry_run:
        parser.error("--apply and --dry-run cannot be combined")
    os.umask(0o077)
    signal_seen = []

    def interrupt(signum, _frame):
        signal_seen.append(signum)

    ops = DSM(lambda: bool(signal_seen))
    if not opt.apply:
        cfg = load_config(opt.config)
        validate_legacy(cfg)
        show_plan(cfg, ops, opt.rollback)
        return 0
    if os.geteuid() != 0:
        raise RuntimeError("Apply requires root")
    guarded_file(opt.config)
    guarded_file(LEGACY)
    with lock(opt.config.with_suffix(".lock")):
        cfg = load_config(opt.config)
        validate_legacy(cfg)
        if opt.rollback:
            atomic_json(opt.config, {**cfg, "mode": "legacy"})
            print("Selected the verified legacy Task 19 script for the next invocation")
            return 0
        if not opt.receipt.parent.is_dir():
            raise RuntimeError("Create the private receipt directory before enabling the supervisor")
        with lock(LOCK):
            if cfg["mode"] == "legacy":
                if active_backup():
                    raise RuntimeError("Another Task 14 operation is active")
                return subprocess.call(["/bin/bash", str(LEGACY)])
            signal.signal(signal.SIGTERM, interrupt)
            signal.signal(signal.SIGINT, interrupt)
            return run_selective(ops, opt.receipt)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)

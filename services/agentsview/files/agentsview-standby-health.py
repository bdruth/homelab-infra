"""Observe the Synology AgentsView standby and notify on sustained failures."""

import argparse
import configparser
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import time


DOCKER = "/usr/local/bin/docker"
DOCKER_UNIT = "pkg-ContainerManager-dockerd.service"
BACKUP_LOG = Path("/var/packages/HyperBackup/var/log/hyperbackup.log")
BACKUP_RESULT = Path("/volume1/@appdata/HyperBackup/last_result/backup.last")
STATE_DIR = Path("/var/lib/agentsview-standby-health")
NOTIFY = "/usr/syno/bin/synodsmnotify"
NOTIFICATION_KEY = "HomelabAgentsViewStandby"
BACKUP_START = re.compile(
    r"^(\S+) \S+ img_backup\[\d+\]: .*Cloud Backup Task has been started: task_ID: 14\s*$"
)
CONDITIONS = {
    "unavailable": (300, "The standby container or Docker has been unavailable for five minutes."),
    "probe-failed": (300, "Unable to read the standby container state for five minutes."),
    "startup": (5400, "The standby has not become healthy after 90 minutes."),
    "unhealthy": (900, "The standby has stayed unhealthy for 15 minutes after reaching readiness."),
    "restarted": (0, "The standby restarted outside an observed Task 14 Docker shutdown."),
}


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=6).stdout.strip()


def backup_starts(path, clock_offset):
    with path.open("rb") as stream:
        if stream.seek(0, os.SEEK_END) > 131072:
            stream.seek(-131072, os.SEEK_END)
            stream.readline()
        else:
            stream.seek(0)
        for line in stream:
            match = BACKUP_START.fullmatch(line.decode(errors="replace"))
            if match:
                try:
                    date = datetime.fromisoformat(match[1].replace("Z", "+00:00"))
                    if date.tzinfo is not None:
                        yield date.timestamp() - clock_offset
                except ValueError:
                    continue


def task14_worker(procs=Path("/proc")):
    for proc in procs.glob("[0-9]*"):
        try:
            if (proc / "comm").read_bytes().strip() != b"img_backup":
                continue
            args = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        except OSError:
            continue
        if args[0].rsplit(b"/", 1)[-1] == b"img_backup" and args[1:] == [b"-B", b"-w", b"-k", b"14"]:
            return True
    return False


def planned_shutdown(inactive, end, starts):
    """Require a matching Task 14 start inside the native Docker down interval."""
    return inactive > 0 and end > inactive and any(
        inactive - 2 <= start <= min(end, inactive + 120) for start in starts
    )


def completed_task14(path, clock_offset):
    """Read this task's last recorded start and end in the monotonic clock."""
    result = configparser.ConfigParser(interpolation=None)
    try:
        with path.open() as stream:
            result.read_file(stream)
        task = result["task_14"]
        start = int(task["start_time"].strip(' "')) - clock_offset
        end = int(task["end_time"].strip(' "')) - clock_offset
    except (OSError, configparser.Error, KeyError, ValueError):
        return None
    return (start, end) if 0 < start < end else None


def witnessed_backup_recovery(state, sample):
    """Correlate a previously witnessed shutdown with the recorded Task 14 completion."""
    completed = sample.get("completed_backup")
    if completed is None:
        return False
    try:
        inactive = int(state.get("expected_inactive")) / 1_000_000
        prior_daemon = int(state.get("daemon")) / 1_000_000
        daemon = int(sample.get("daemon")) / 1_000_000
    except (TypeError, ValueError):
        return False
    start, end = completed
    return (
        0 < prior_daemon < inactive
        and inactive - 2 <= start <= inactive + 120
        and inactive < daemon
        and end <= daemon <= end + 120
    )


def observe(now):
    sample = {
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "daemon": None, "inactive_epoch": None, "generation": None,
        "health": "probe-failed", "worker_running": False, "maintenance": False,
        "planned_restart": False, "completed_backup": None,
    }
    try:
        units = dict(line.split("=", 1) for line in command(
            "systemctl", "show", DOCKER_UNIT,
            "-p", "ActiveState", "-p", "ExecMainStartTimestampMonotonic",
            "-p", "InactiveEnterTimestampMonotonic", "-p", "InactiveExitTimestampMonotonic",
        ).splitlines())
        active = units["ActiveState"] == "active"
        inactive_epoch = units["InactiveEnterTimestampMonotonic"]
        inactive = int(inactive_epoch) / 1_000_000
        end = int(units["InactiveExitTimestampMonotonic"]) / 1_000_000 if active else now
        daemon = units["ExecMainStartTimestampMonotonic"]
    except (subprocess.SubprocessError, KeyError, ValueError):
        return sample
    clock_offset = time.time() - time.monotonic()
    try:
        planned = planned_shutdown(inactive, end, backup_starts(BACKUP_LOG, clock_offset))
    except OSError:
        planned = False
    worker_running = not active and task14_worker()
    sample.update(daemon=daemon, inactive_epoch=inactive_epoch, health="unavailable",
                  worker_running=worker_running, maintenance=planned and worker_running,
                  planned_restart=planned and active)
    if not active:
        return sample
    if not planned:
        sample["completed_backup"] = completed_task14(BACKUP_RESULT, clock_offset)
    try:
        found = command(
            DOCKER, "ps", "--all", "--quiet", "--no-trunc",
            "--filter", "label=com.docker.compose.project=agentsview-pilot",
            "--filter", "label=com.docker.compose.service=agentsview",
        ).splitlines()
        if len(found) > 1:
            raise ValueError("Multiple standby containers")
        if found:
            identity = found[0]
            status, started, health = command(
                DOCKER, "inspect", "--format",
                "{{.State.Status}} {{.State.StartedAt}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
                identity,
            ).split()
            if status == "running":
                if health not in ("healthy", "starting", "unhealthy"):
                    raise ValueError("Unknown standby health")
                sample.update(generation=identity + "/" + started, health=health)
    except (subprocess.SubprocessError, ValueError):
        sample["health"] = "probe-failed"
    return sample


def evaluate(previous, sample, now):
    """Return next private state, condition and any notifications due on this poll."""
    if previous.get("boot") != sample["boot"]:
        previous = {}
    state = {**previous, "boot": sample["boot"]}
    due = []
    health = sample["health"]
    generation = sample["generation"]
    if sample["maintenance"]:
        state["expected_inactive"] = sample["inactive_epoch"]
    witnessed = sample["inactive_epoch"] is not None and sample["inactive_epoch"] == state.get("expected_inactive")
    if generation:
        if generation != state.get("generation"):
            # DSM can restamp inactive-enter while dockerd is starting. In that
            # case corroborate the saved shutdown marker against the task's end.
            planned = sample["daemon"] != state.get("daemon") and (
                sample["planned_restart"] or witnessed or witnessed_backup_recovery(state, sample)
            )
            if state.get("generation") and not planned and now - state.get("last_restart", -900) >= 900:
                due.append("restarted")
                state["last_restart"] = now
            state.update(generation=generation, ready=False)
            state.pop("expected_inactive", None)
            state.pop("condition", None)
        state["daemon"] = sample["daemon"]
        if health == "healthy":
            state["ready"] = True

    if (witnessed and sample["worker_running"]) or health == "healthy":
        condition = None
    elif health in ("unavailable", "probe-failed"):
        condition = health
    else:
        condition = "unhealthy" if state.get("ready") else "startup"

    if state.get("condition") != condition or "since" not in state:
        state.update(condition=condition, since=now, notified=False)
    if condition and not state["notified"] and now - state["since"] >= CONDITIONS[condition][0]:
        state["notified"] = True
        due.append(condition)
    return state, condition, due


def save_state(path, state):
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(state) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="read native state and report without updating or notifying")
    args = parser.parse_args()
    now = time.monotonic()
    if args.check:
        sample = observe(now)
        print(json.dumps({key: sample[key] for key in ("health", "maintenance", "planned_restart")}))
        return
    path = STATE_DIR / "state.json"
    with (STATE_DIR / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            previous = json.loads(path.read_text())
        except FileNotFoundError:
            previous = {}
        state, condition, due = evaluate(previous, observe(now), now)
        pending = list(dict.fromkeys(
            [alert for alert in state.get("pending", []) if alert in ("restarted", condition)] + due
        ))
        state["pending"] = pending
        save_state(path, state)
        if condition != previous.get("condition"):
            print("AgentsView standby condition: " + (condition or "clear"), flush=True)
        for alert in pending[:]:
            variables = json.dumps({"%REASON%": CONDITIONS[alert][1]})
            command(NOTIFY, "@administrators", NOTIFICATION_KEY, variables)
            pending.remove(alert)
            save_state(path, state)
            print("AgentsView standby notification sent: " + alert, flush=True)


if __name__ == "__main__":
    main()

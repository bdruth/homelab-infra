"""Observe the Synology AgentsView standby and notify on sustained failures."""

import argparse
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
STATE_DIR = Path("/var/lib/agentsview-standby-health")
NOTIFY = "/usr/syno/bin/synodsmnotify"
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


def observe(now):
    sample = {
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "daemon": None, "inactive_epoch": None, "generation": None,
        "health": "probe-failed", "worker_running": False, "maintenance": False,
        "planned_restart": False,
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
    try:
        clock_offset = time.time() - time.monotonic()
        planned = planned_shutdown(inactive, end, backup_starts(BACKUP_LOG, clock_offset))
    except OSError:
        planned = False
    worker_running = not active and task14_worker()
    sample.update(daemon=daemon, inactive_epoch=inactive_epoch, health="unavailable",
                  worker_running=worker_running, maintenance=planned and worker_running,
                  planned_restart=planned and active)
    if not active:
        return sample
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
            planned = (sample["planned_restart"] or witnessed) and sample["daemon"] != state.get("daemon")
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
        for alert in due:
            command(NOTIFY, "@administrators", "AgentsView standby", CONDITIONS[alert][1])
            print("AgentsView standby notification sent: " + alert, flush=True)
        if condition != previous.get("condition"):
            print("AgentsView standby condition: " + (condition or "clear"), flush=True)
        temporary = path.with_suffix(".new")
        temporary.write_text(json.dumps(state) + "\n")
        temporary.replace(path)


if __name__ == "__main__":
    main()

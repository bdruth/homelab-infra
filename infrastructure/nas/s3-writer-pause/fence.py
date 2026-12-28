"""Pause the known scheduled S3 writers while preserving their exact prior state."""
import argparse
import contextlib
import fcntl
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

AMAZON_SYNC = ("bruth", "amazon-to-monarch", "sync.yml")
WORKFLOWS = (
    AMAZON_SYNC,
    ("bruth", "award-flight-researcher", "poll.yml"),
    ("bruth", "award-flight-researcher", "watch.yml"),
    ("bruth", "homelab-infra", "infrastructure-deploy.yml"),
)
BLUE = "192.168.7.2"
GREEN = "192.168.7.4"
ACTIVE_RUN_STATES = ("requested", "pending", "queued", "waiting", "in_progress")
DISABLED = {"disabled", "disabled_manually"}
LOGIN = "gitea.cusack-ruth.name"


def need(test, message):
    if not test:
        raise RuntimeError(message)


def tea(method, path):
    result = subprocess.run(
        ["tea", "api", "--login", LOGIN, "-X", method, path],
        capture_output=True, text=True, timeout=20,
    )
    need(result.returncode == 0, f"Gitea {method} {path} failed")
    return json.loads(result.stdout) if result.stdout.strip() else None


def cron():
    directory = Path(__file__).resolve().parent
    helper = (directory / "pihole-cron.py").read_bytes()
    hosts = directory.parents[2] / ".gitea" / "ssh_known_hosts"

    def invoke(host, *args):
        need(host in (BLUE, GREEN), "unexpected Pi-hole")
        need(args == ("observe",) or (host == BLUE and len(args) == 3 and args[0] in ("pause","restore")),
             "unexpected Pi-hole command")
        command = shlex.join(("/usr/bin/python3", "-", *args))
        operation = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "IdentityAgent=none",
             "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={hosts}",
             "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no",
             "-o", "ConnectTimeout=8", f"root@{host}", command],
            input=helper, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
        need(operation.returncode == 0, f"Pi-hole {host} {args[0]} failed")
        return json.loads(operation.stdout)
    return invoke


def workflow_url(key):
    owner, repo, name = key
    return f"repos/{owner}/{repo}/actions/workflows/{name}"


def workflow_snapshot(api, key):
    owner, repo, name = key
    path = f".gitea/workflows/{name}"
    current = api("GET", workflow_url(key))
    need(current["id"] == name and current["path"] == path, f"workflow identity changed for {key}")
    need(current["state"] == "active" or current["state"] in DISABLED, f"unknown workflow state for {key}")
    content = api("GET", f"repos/{owner}/{repo}/contents/{path}?ref=main")
    need(content["path"] == path and content["type"] == "file" and bool(content["sha"]),
         f"workflow source did not resolve for {key}")
    return dict(state=current["state"], contents_sha=content["sha"])


def active_runs(api, key):
    result = {}
    for state in ACTIVE_RUN_STATES:
        response = api("GET", f"{workflow_url(key)}/runs?status={state}&limit=50")
        count = response["total_count"]
        rows = response["workflow_runs"]
        need(isinstance(count, int) and 0 <= len(rows) <= count and (count == 0 or rows),
             f"incomplete runs response for {key}")
        for row in rows:
            need(row["status"] in ACTIVE_RUN_STATES, f"unexpected filtered run state for {key}")
            result[str(row["id"])] = row["status"]
    return result


def inspect(api, read_cron, workflows=WORKFLOWS):
    status = {}
    for workflow in workflows:
        status["/".join(workflow)] = {
            **workflow_snapshot(api, workflow),
            "writing_runs": active_runs(api, workflow),
        }
    blue = read_cron(BLUE, "observe")
    green = read_cron(GREEN, "observe")
    need(not green["enabled"] and not green["backup_pids"], "unexpected Green Pi-hole writer")
    return {"workflows": status, "blue": blue, "green": green}


def write_private(path, data):
    fd, scratch = tempfile.mkstemp(prefix=".writer-pause-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(scratch):
            os.unlink(scratch)


@contextlib.contextmanager
def lock_journal(journal):
    os.umask(0o077)
    info = journal.parent.stat()
    need(info.st_uid == os.geteuid() and (info.st_mode & 0o077) == 0 and not journal.parent.is_symlink(),
         "journal must be in a private operator directory")
    handle = os.open(journal.parent / "writer-pause.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(handle, "a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def restore(api, read_cron, journal, record):
    problems = []
    if record["cron_paused"]:
        try:
            observed = read_cron(BLUE, "restore", record["transaction"], record["blue_before"])
            need(observed["enabled"] and observed["sha256"] == record["blue_before"], "Blue cron rollback differs")
            record["cron_paused"] = False
            write_private(journal, record)
        except Exception as error:
            problems.append(str(error))
    for identifier in list(reversed(record["changed_workflows"])):
        try:
            workflow = tuple(identifier.split("/"))
            current = workflow_snapshot(api, workflow)
            expected = record["workflow_before"][identifier]
            need(current["contents_sha"] == expected["contents_sha"], f"workflow source changed for {identifier}")
            if current["state"] in DISABLED:
                api("PUT", workflow_url(workflow) + "/enable")
            need(workflow_snapshot(api, workflow)["state"] == "active", f"workflow did not restore for {identifier}")
            record["changed_workflows"].remove(identifier)
            write_private(journal, record)
        except Exception as error:
            problems.append(str(error))
    record["phase"] = "restore_failed" if problems else "restored"
    record["recovery_errors"] = problems
    write_private(journal, record)
    need(not problems, "writer restoration requires attention; inspect the private checkpoint")
    return record


def verify_paused_workflow(identifier, current, before):
    need(
        current["state"] in DISABLED and current["contents_sha"] == before["contents_sha"],
        f"workflow state or contents changed for {identifier}",
    )


def pause(api, read_cron, journal, expected, workflows=WORKFLOWS, timeout=240, quiet=75, period=10):
    need(not journal.exists(), "journal already exists")
    snapshot = inspect(api, read_cron, workflows)
    need(snapshot["blue"]["enabled"], "expected managed Blue backup cron before pausing")
    need(snapshot["blue"]["sha256"] == expected["blue"]["sha256"], "Blue cron changed after preflight")
    need(snapshot["workflows"].keys() == expected["workflows"].keys(),
         "workflow scope changed after preflight; run plan again")
    keys = ("state", "contents_sha")
    metadata = {name: {key: details[key] for key in keys} for name, details in snapshot["workflows"].items()}
    need(all(metadata[name] == {key: expected["workflows"][name][key] for key in keys} for name in metadata),
         "workflow metadata changed after preflight")
    record = {
        "transaction": uuid.uuid4().hex, "phase": "pausing", "workflow_before": metadata,
        "changed_workflows": [], "cron_paused": False,
        "blue_before": snapshot["blue"]["sha256"], "blue_after": snapshot["blue"]["paused_sha256"],
    }
    write_private(journal, record)
    try:
        for workflow in workflows:
            identifier = "/".join(workflow)
            need(workflow_snapshot(api, workflow) == metadata[identifier], f"workflow changed for {identifier}")
            if metadata[identifier]["state"] == "active":
                record["changed_workflows"].append(identifier)
                write_private(journal, record)
                api("PUT", workflow_url(workflow) + "/disable")
                verify_paused_workflow(identifier, workflow_snapshot(api, workflow), metadata[identifier])
        record["cron_paused"] = True
        write_private(journal, record)
        result = read_cron(BLUE, "pause", record["transaction"], record["blue_before"])
        need(not result["enabled"] and result["sha256"] == record["blue_after"], "Blue cron did not pause")
        deadline = time.monotonic() + timeout
        quiet_from = None
        while time.monotonic() < deadline:
            status = inspect(api, read_cron, workflows)
            now = time.monotonic()
            if now >= deadline:
                break
            for identifier, row in status["workflows"].items():
                verify_paused_workflow(identifier, row, metadata[identifier])
            need(not status["blue"]["enabled"] and status["blue"]["sha256"] == record["blue_after"], "Blue cron changed")
            idle = not status["blue"]["backup_pids"] and not any(row["writing_runs"] for row in status["workflows"].values())
            if not idle:
                quiet_from = None
            elif quiet_from is None:
                quiet_from = now
            elif now - quiet_from >= quiet:
                record["phase"] = "drained"
                write_private(journal, record)
                return record
            time.sleep(period)
        raise RuntimeError("known writers did not drain before the deadline")
    except (Exception, KeyboardInterrupt):
        restore(api, read_cron, journal, record)
        raise


def verify_journal_workflows(record, workflows, *, allow_previous=False):
    configured = {"/".join(workflow) for workflow in workflows}
    recorded = set(record["workflow_before"])
    previous = configured - {"/".join(AMAZON_SYNC)}
    need(recorded == configured or (allow_previous and recorded == previous),
         "writer checkpoint scope differs from the current workflow list")
    need(set(record["changed_workflows"]) <= recorded,
         "unexpected workflow in rollback checkpoint")


def check_held(api, read_cron, record, workflows=WORKFLOWS):
    verify_journal_workflows(record, workflows)
    need(record["phase"] == "drained", "no recorded drained writer pause")
    status = inspect(api, read_cron, workflows)
    need(status["blue"]["sha256"] == record["blue_after"] and not status["blue"]["enabled"]
         and not status["blue"]["backup_pids"], "Blue cron changed or a backup is running")
    for identifier, row in status["workflows"].items():
        verify_paused_workflow(identifier, row, record["workflow_before"][identifier])
        need(not row["writing_runs"], f"workflow has active runs for {identifier}")
    return {"transaction": record["transaction"], "phase": "held", "checked_workflows": len(status["workflows"])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("plan", "pause", "check-held", "restore"))
    parser.add_argument("--journal", type=lambda path: Path(path).absolute())
    parser.add_argument("--expected-plan", type=Path)
    options = parser.parse_args()
    remote = cron()
    if options.mode == "plan":
        print(json.dumps(inspect(tea, remote), indent=2, sort_keys=True))
        return
    need(options.journal is not None, "pause, check-held and restore need a private journal path")
    with lock_journal(options.journal):
        if options.mode == "pause":
            need(options.expected_plan is not None, "pause requires the saved preflight")
            result = pause(tea, remote, options.journal, json.loads(options.expected_plan.read_bytes()))
        else:
            recorded = json.loads(options.journal.read_bytes())
            if options.mode == "check-held":
                result = check_held(tea, remote, recorded)
            else:
                verify_journal_workflows(recorded, WORKFLOWS, allow_previous=True)
                result = restore(tea, remote, options.journal, recorded)
    print(json.dumps({"transaction": result["transaction"], "phase": result["phase"]}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"S3 writer operation failed: {error}", file=sys.stderr)
        sys.exit(1)

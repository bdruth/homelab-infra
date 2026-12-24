"""Drain the local Tailnet DNS reconciler and verify its OpenTofu lock."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit

from fence import lock_journal, need, write_private

TIMER = "homelab-tailnet-dns.timer"
SERVICE = "homelab-tailnet-dns.service"
INSTALL = Path("/usr/local/libexec/homelab-tailnet-dns")
CONFIG = Path("/etc/homelab-tailnet-dns")
JOURNAL_DIR = Path("/var/lib/homelab-tailnet-dns-cutover")


def command(*args, input_text=None):
    result = subprocess.run(args, input=input_text, text=True, capture_output=True, timeout=20)
    need(result.returncode == 0, f"{args[0]} failed during the Tailnet DNS check")
    return result.stdout


def read_root_file(path, private=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        permissions = 0o077 if private else 0o022
        need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and (info.st_mode & permissions) == 0,
             f"unexpected ownership or mode for {path.name}")
        return stream.read()


def digest(path):
    return hashlib.sha256(read_root_file(path)).hexdigest()


def settings(text, key):
    values = re.findall(r'^[ \t]*' + key + r'[ \t]*=[ \t]*"([^"\r\n]+)"[ \t]*(?:(?:#|//)[^\r\n]*)?$', text, re.M)
    need(len(values) == 1, f"expected one quoted {key} in the installed backend")
    return values[0]


def lock_urls(backend, configuration):
    for flag in ("use_lockfile", "use_path_style"):
        need(re.findall(r"^\s*" + flag + r"\s*=\s*(true|false)[ \t]*$", configuration, re.M) == ["true"],
             f"the installed OpenTofu root must enable {flag}")
    region = settings(configuration, "region")
    bucket = settings(backend, "bucket")
    key = settings(backend, "key")
    origin = settings(backend, "s3")
    endpoint = urlsplit(origin)
    need(re.fullmatch(r"[a-z0-9-]+", region) and re.fullmatch(r"[a-z0-9][a-z0-9.-]+", bucket),
         "invalid S3 region or bucket")
    need(endpoint.scheme == "https" and endpoint.hostname and not endpoint.username
         and not endpoint.password and endpoint.path in ("", "/") and not endpoint.query and not endpoint.fragment,
         "the installed S3 endpoint must be an HTTPS origin")
    url = f"{origin.rstrip('/')}/{bucket}/{quote(key, safe='/')}"
    return region, url, url + ".tflock"


def probe():
    region, state, lock = lock_urls(
        read_root_file(CONFIG / "backend.tfbackend").decode(),
        read_root_file(INSTALL / "main.tf").decode(),
    )
    credentials = {}
    for line in read_root_file(CONFIG / "credentials", private=True).decode().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
            name = name.strip()
            parts = shlex.split(value, comments=True)
            need(name not in credentials and len(parts) == 1 and parts[0], f"invalid {name} assignment")
            credentials[name] = parts[0]
    need({"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"} <= credentials.keys(), "missing S3 credentials")
    auth = credentials["AWS_ACCESS_KEY_ID"] + ":" + credentials["AWS_SECRET_ACCESS_KEY"]
    config = "user = " + json.dumps(auth) + "\n"
    if "AWS_SESSION_TOKEN" in credentials:
        config += "header = " + json.dumps("x-amz-security-token: " + credentials["AWS_SESSION_TOKEN"]) + "\n"
    return [
        int(command("curl", "-q", "--head", "--silent", "--show-error", "--proto", "=https",
                    "--noproxy", "*", "--max-time", "8", "--aws-sigv4", f"aws:amz:{region}:s3",
                    "--config", "-", "--output", "/dev/null", "--write-out", "%{http_code}",
                    "--url", url, input_text=config))
        for url in (state, lock)
    ]


def unit(name, properties):
    arguments = [f"--property={property_name}" for property_name in properties.split()]
    result = command("systemctl", "show", *arguments, name)
    return dict(line.split("=", 1) for line in result.splitlines())


class Host:
    def __init__(self, timer=TIMER, service=SERVICE, inputs=()):
        self.timer = timer
        self.service = service
        self.inputs = inputs

    def snapshot(self):
        common = "LoadState FragmentPath DropInPaths NeedDaemonReload ActiveState Job"
        timer = unit(self.timer, common + " Triggers UnitFileState ActiveEnterTimestampMonotonic")
        service = unit(self.service, common + " Type Result MainPID ControlPID InvocationID InactiveEnterTimestampMonotonic")
        need(timer["Triggers"].split() == [self.service], "unexpected timer target")
        need(service["Type"] == "oneshot", "the timer target must be a oneshot")
        for state in (timer, service):
            need(state["LoadState"] == "loaded" and state["FragmentPath"], "expected installed systemd units")
            need(state["NeedDaemonReload"] == "no", "the loaded systemd units need a daemon reload")
        files = [Path(state["FragmentPath"]) for state in (timer, service)]
        files.extend(Path(path) for state in (timer, service) for path in shlex.split(state["DropInPaths"]))
        identity = {
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "files": {str(path): digest(path) for path in (*files, *self.inputs)},
            "enablement": timer.get("UnitFileState", ""),
        }
        return {"identity": identity, "active": timer["ActiveState"],
                "active_since": timer["ActiveEnterTimestampMonotonic"], "timer_job": timer["Job"], "service": service}

    def stop(self):
        command("systemctl", "stop", self.timer)

    def start(self):
        command("systemctl", "start", self.timer)


def idle_service(state):
    service = state["service"]
    return (service["ActiveState"] == "inactive" and service["Result"] == "success"
            and service["MainPID"] == service["ControlPID"] == "0" and not service["Job"])


def require_stopped(state, before):
    need(state["identity"] == before, "the boot, writer configuration, or timer enablement changed")
    need(state["active"] == "inactive" and not state["timer_job"], "the Tailnet DNS timer is active or queued")


def held(host, check_objects, before, expected=None):
    state = host.snapshot()
    require_stopped(state, before)
    need(idle_service(state), "Tailnet DNS service is not cleanly drained")
    if expected is not None:
        need(state["service"] == expected["service"], "the Tailnet DNS service ran after the pause")
        need(state["active_since"] == expected["active_since"], "the Tailnet DNS timer restarted after the pause")
    need(check_objects() == [200, 404], "expected HTTP 200 for state and HTTP 404 for its lock")
    need(host.snapshot() == state, "the writer state changed during the paired S3 checks")
    return state


def restore(host, journal, record):
    current = host.snapshot()
    prior = record["prior"]
    need(current["identity"] == prior["identity"], "writer configuration changed; review the saved timer state")
    need(not current["timer_job"], "the timer already has a pending job")
    if prior["active"] == "active" and current["active"] == "inactive":
        host.start()
    final = host.snapshot()
    need(final["identity"] == prior["identity"] and final["active"] == prior["active"] and not final["timer_job"],
         "the original timer state could not be restored")
    record["phase"] = "restored"
    write_private(journal, record)


def pause(host, check_objects, journal, expected, timeout=200):
    current = host.snapshot()
    need(all(current[key] == expected[key] for key in ("active", "active_since", "identity")),
         "refresh the plan after a timer or writer change")
    need(current["active"] in ("active", "inactive") and not current["timer_job"], "wait for a stable timer")
    record = {"phase": "prepared", "prior": current}
    write_private(journal, record)
    try:
        if current["active"] == "active":
            host.stop()
        deadline = time.monotonic() + timeout
        while True:
            status = host.snapshot()
            require_stopped(status, current["identity"])
            if idle_service(status):
                break
            need(time.monotonic() < deadline, "the Tailnet DNS service did not drain")
            time.sleep(2)
        record["held"] = held(host, check_objects, current["identity"], status)
        record["phase"] = "held"
        write_private(journal, record)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        try:
            restore(host, journal, record)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as rollback:
            raise RuntimeError(f"{error}; timer restoration also failed: {rollback}") from rollback
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "pause", "check-held", "restore"))
    parser.add_argument("--expected-plan", type=Path)
    options = parser.parse_args()
    need(os.geteuid() == 0, "run on the Tailnet DNS host as root")
    host = Host(inputs=(INSTALL / "main.tf", INSTALL / "reconcile.sh", INSTALL / "check-route.py",
                        INSTALL / ".terraform.lock.hcl", CONFIG / "backend.tfbackend"))
    if options.mode == "plan":
        state = host.snapshot()
        codes = probe()
        need(codes[0] == 200 and codes[1] in (200, 404), "the current state and lock could not be inspected")
        print(json.dumps({**state, "s3_http": codes}, indent=2))
        return
    JOURNAL_DIR.mkdir(mode=0o700, exist_ok=True)
    journal = JOURNAL_DIR / "timer.json"
    with lock_journal(journal):
        record = json.loads(read_root_file(journal, private=True)) if journal.exists() else None
        if options.mode == "pause":
            need(not record or record["phase"] == "restored", "review or restore the existing pause first")
            need(options.expected_plan is not None, "pause requires a saved preflight")
            pause(host, probe, journal, json.loads(options.expected_plan.read_text()))
        elif options.mode == "check-held":
            need(record and record["phase"] == "held", "no completed Tailnet DNS pause recorded")
            held(host, probe, record["prior"]["identity"], record["held"])
        else:
            need(record, "no Tailnet DNS pause recorded")
            restore(host, journal, record)
    print(f"Tailnet DNS {options.mode} verified.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Tailnet DNS operation failed: {error}", file=sys.stderr)
        sys.exit(1)

#!/usr/bin/python3
"""Report the Gluetun tunnel and its rootless Podman network cohort."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time


MEMBERS = ("qbittorrent", "bitmagnet", "bitmagnet-postgres")
CURL_CONFIG = "/usr/local/etc/homelab-pg-monitor.curl"
INFLUX_URL = "http://influxdb.cusack-ruth.name:8086/write?db=disk_monitoring&precision=s"
INSPECT_FORMAT = (
    "{{.Name}}\t{{.Id}}\t{{.State.Running}}\t{{.State.Pid}}\t"
    "{{.HostConfig.NetworkMode}}\t{{.State.StartedAt}}"
)

FAILURE_FORMAT = (
    "{{.State.Running}}\t{{.State.Restarting}}\t{{.State.ExitCode}}\t"
    "{{.RestartCount}}\t{{json .State.Error}}"
)
ERROR_CLASSES = (
    ("port_binding", r"address already in use|port is already allocated"),
    ("network_namespace", r"netns|network namespace|netavark"),
    ("mount_or_storage", r"\bmount\b|no space left|input/output error|read-only file system"),
    ("permission", r"permission denied|operation not permitted"),
)


def snapshot():
    try:
        result = subprocess.run(
            ["/usr/bin/podman", "container", "inspect", "--format", INSPECT_FORMAT, "gluetun", *MEMBERS],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=5,
        )
        containers = {}
        for row in result.stdout.splitlines():
            name, identity, running, pid, mode, started = row.split("\t")
            if running == "true" and pid.isdecimal() and int(pid) > 0:
                namespace = (Path("/proc") / pid / "ns/net").readlink()
                containers[name.lstrip("/")] = (identity, pid, mode, started, namespace)
        return containers
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def probe_tunnel(identity):
    try:
        return subprocess.run(
            ["/usr/bin/podman", "exec", identity, "/gluetun-entrypoint", "healthcheck"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def sample():
    before = snapshot()
    vpn = before.get("gluetun")
    if not vpn:
        return {"up": 0, "tunnel_healthy": 0, "matched_members": 0}

    vpn_id, _, _, _, namespace = vpn
    matched = 0
    for name in MEMBERS:
        member = before.get(name)
        if member and member[2] == f"container:{vpn_id}" and member[4] == namespace:
            matched += 1

    tunnel_healthy = probe_tunnel(vpn_id)
    # A restart can preserve the container ID while replacing its process and network namespace.
    stable = snapshot() == before
    return {
        "up": int(stable and tunnel_healthy and matched == len(MEMBERS)),
        "tunnel_healthy": int(stable and tunnel_healthy),
        "matched_members": matched if stable else 0,
    }


def engine_failure_state(name):
    """Capture a small Podman status record without logging native error text."""
    try:
        result = subprocess.run(
            ["/usr/bin/podman", "container", "inspect", "--format", FAILURE_FORMAT, name],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=4,
        )
        running, restarting, exit_code, restarts, error_text = result.stdout.strip().split("\t", 4)
        error = json.loads(error_text)
        if running not in ("true", "false") or restarting not in ("true", "false"):
            return {"state": "unavailable"}
        state = "stopped"
        if restarting == "true":
            state = "restarting"
        elif running == "true":
            state = "running"
        error_class = "none"
        if error:
            error_class = next(
                (key for key, pattern in ERROR_CLASSES if re.search(pattern, str(error), re.IGNORECASE)),
                "other",
            )
        return {"state": state, "exit_code": int(exit_code), "restart_count": int(restarts),
                "error_class": error_class}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"state": "unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-only", action="store_true", help="Print the status without writing a metric.")
    options = parser.parse_args()
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    result = sample()
    if options.probe_only:
        print(json.dumps(result, sort_keys=True))
        return 0 if result["up"] else 1

    if not result["up"]:
        status = json.dumps({"health": result, "engine": engine_failure_state("gluetun")}, sort_keys=True)
        print(f"YAMS VPN unhealthy {status}", flush=True)

    fields = ",".join(f"{key}={value}i" for key, value in result.items())
    metric = f"yams_vpn_health,host=ubuntu-22 {fields} {int(time.time())}"
    try:
        response = subprocess.run(
            [
                "/usr/bin/curl", "--silent", "--config", CURL_CONFIG,
                "--output", "/dev/null", "--write-out", "%{http_code}",
                "--max-time", "12", "--data-binary", "@-", INFLUX_URL,
            ],
            input=metric,
            text=True,
            capture_output=True,
            timeout=14,
        )
    except (OSError, subprocess.SubprocessError):
        print("YAMS VPN metric write failed.")
        return 1
    if response.returncode != 0 or response.stdout != "204":
        print("YAMS VPN metric write did not return HTTP 204.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

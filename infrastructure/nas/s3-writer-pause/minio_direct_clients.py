#!/usr/bin/env python3
"""Observe direct client connections to the private MinIO source backends."""

import argparse
from collections import Counter
from ipaddress import ip_address
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

from minio_multipart import IMAGE, NODES, ObservationError, docker
from nginx_drain import BACKEND_PORTS, CONTAINER, process_start

NAMES = (*NODES, CONTAINER)
FIELDS = ("Name", "Id", "Image", "State", "NetworkSettings", "HostConfig.PortBindings")
INSPECT = "[" + ",".join("{{json ." + name + "}}" for name in FIELDS) + "]"


def topology():
    containers = [
        dict(zip(FIELDS, json.loads(line), strict=True))
        for line in docker("inspect", "--format", INSPECT, *NAMES).splitlines()
    ]
    if [item["Name"] for item in containers] != [f"/{name}" for name in NAMES]:
        raise ObservationError("expected the complete MinIO source cohort")
    for item in containers[:-1]:
        state = item["State"]
        ports = item["NetworkSettings"].get("Ports") or {}
        bindings = item["HostConfig.PortBindings"] or {}
        if item["Image"] != IMAGE or state["Health"]["Status"] != "healthy":
            raise ObservationError("a backend differs from the healthy source identity")
        if any(ports.values()) or any(bindings.values()):
            raise ObservationError("a backend publishes a host port")

    pids = [item["State"]["Pid"] for item in containers]
    if any(not item["State"]["Running"] for item in containers) or min(pids) <= 1:
        raise ObservationError("the proxy or a backend is unavailable")
    namespaces = [Path(f"/proc/{pid}/ns/net").stat().st_ino for pid in pids]
    if len(set(namespaces)) != len(NAMES) or Path("/proc/1/ns/net").stat().st_ino in namespaces:
        raise ObservationError("the proxy and backends need dedicated network namespaces")

    memberships = [item["NetworkSettings"]["Networks"] for item in containers]
    if len(memberships[0]) != 1:
        raise ObservationError("the source backend network is ambiguous")
    name = next(iter(memberships[0]))
    if any(set(networks) != {name} for networks in memberships):
        raise ObservationError("the proxy and backends do not share exactly one network")
    network, = json.loads(docker("network", "inspect", name))
    ids = [item["Id"] for item in containers]
    if network["Driver"] != "bridge" or set(network["Containers"]) != set(ids):
        raise ObservationError("the source bridge has unexpected members")
    members = [networks[name] for networks in memberships]
    if any(member["NetworkID"] != network["Id"] for member in members):
        raise ObservationError("the source bridge identity changed")
    addresses = [
        {ip_address(member[key]) for key in ("IPAddress", "GlobalIPv6Address") if member.get(key)}
        for member in members
    ]
    if not all(addresses) or len(set.union(*addresses)) != sum(map(len, addresses)):
        raise ObservationError("the source network has incomplete or shared addresses")

    generations = tuple(zip(ids, pids, namespaces, (process_start(pid) for pid in pids), strict=True))
    return network["Id"], generations, addresses


def endpoint(field):
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{32}):[0-9A-Fa-f]{4}", field):
        raise ObservationError("invalid socket endpoint")
    address, port = field.split(":")
    packed = b"".join(struct.pack("=I", int(address[i:i + 8], 16)) for i in range(0, len(address), 8))
    peer = ip_address(packed)
    if peer.version == 6 and peer.ipv4_mapped is not None:
        peer = peer.ipv4_mapped
    return peer, int(port, 16)


def count_clients(tables, backends, proxy):
    counts = Counter()
    for table in tables:
        lines = table.splitlines()
        if not lines or not {"rem_address", "remote_address"}.intersection(lines[0].split()):
            raise ObservationError("unexpected procfs socket table")
        for row in lines[1:]:
            _, local, remote, state, *_ = row.split()
            if not re.fullmatch(r"[0-9A-F]{2}", state) or not 1 <= int(state, 16) <= 12:
                raise ObservationError("invalid TCP state")
            _, port = endpoint(local)
            if port not in BACKEND_PORTS or state in {"06", "07", "0A"}:
                continue
            peer, _ = endpoint(remote)
            if peer in backends:
                continue
            counts["proxy" if peer in proxy else "direct"] += 1
    return {"proxy": counts["proxy"], "direct": counts["direct"]}


def observe():
    before = topology()
    _, generations, addresses = before
    tables = [
        Path(f"/proc/{pid}/net/{family}").read_text()
        for _, pid, _, _ in generations[:-1] for family in ("tcp", "tcp6")
    ]
    counts = count_clients(tables, set.union(*addresses[:-1]), addresses[-1])
    if topology() != before:
        raise ObservationError("the source topology changed while observing")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observe", action="store_true", help="Report counts during ordinary operation.")
    args = parser.parse_args()
    try:
        counts = observe()
    except ObservationError as error:
        print(json.dumps({"clear": False, "blocker": str(error)}))
        return 2
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"clear": False, "blocker": "observation unavailable",
                          "error_type": type(error).__name__}))
        return 2
    clear = not any(counts.values())
    print(json.dumps({"clear": clear, "connections": counts}))
    return 0 if clear or args.observe else 1


if __name__ == "__main__":
    sys.exit(main())

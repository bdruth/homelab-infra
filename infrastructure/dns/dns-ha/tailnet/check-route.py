#!/usr/bin/env python3
"""Check a saved split-DNS plan against the connected tailnet and DNS."""

import argparse
import ipaddress
import json
import subprocess
import sys

DOMAIN = "cusack-ruth.name"
ROUTE = "tailscale_dns_split_nameservers.homelab"


def has_unknown_values(value):
    if isinstance(value, dict):
        return any(has_unknown_values(item) for item in value.values())
    if isinstance(value, list):
        return any(has_unknown_values(item) for item in value)
    return value is True


def planned_nameservers(plan):
    if plan.get("errored") or plan.get("complete") is False:
        raise ValueError("OpenTofu did not produce a complete plan")
    resources = plan["planned_values"]["root_module"]["resources"]
    managed = [item for item in resources if item["mode"] == "managed"]
    if [item["address"] for item in managed] != [ROUTE]:
        raise ValueError("The plan must manage only the existing split-DNS route")
    route = managed[0]
    if route["values"]["domain"] != DOMAIN:
        raise ValueError("The plan does not target the homelab split-DNS domain")

    addresses = {ipaddress.IPv4Address(value) for value in route["values"]["nameservers"]}
    if len(addresses) != 2:
        raise ValueError("The plan must specify two distinct IPv4 nameservers")

    for item in plan.get("resource_changes", []):
        if item["mode"] != "managed" or item["change"]["actions"] == ["no-op"]:
            continue
        change = item["change"]
        if item["address"] != ROUTE or change["actions"] != ["update"]:
            raise ValueError("The plan contains a change outside the existing split-DNS route")
        before = change["before"]
        after = change["after"]
        if (
            before.get("domain") != DOMAIN
            or after.get("domain") != DOMAIN
            or {key: value for key, value in before.items() if key != "nameservers"}
            != {key: value for key, value in after.items() if key != "nameservers"}
            or has_unknown_values(change.get("after_unknown", {}))
            or set(after["nameservers"]) != {str(address) for address in addresses}
        ):
            raise ValueError("The in-place update must change only the known resolver addresses")
    return addresses


def online_nameservers(status, suffix):
    if status["BackendState"] != "Running":
        raise ValueError("The local Tailscale client is not running")

    addresses = set()
    for index in (1, 2):
        name = f"dns-ha-{index}.{suffix}"
        peer, = (item for item in status["Peer"].values()
                 if item["Online"] and item["DNSName"].rstrip(".") == name)
        ipv4, = (address for address in map(ipaddress.ip_address, peer["TailscaleIPs"])
                 if address.version == 4)
        addresses.add(ipv4)
    return addresses


def query(address, name, transport):
    flags = [transport, "+ignore"] if transport == "+notcp" else [transport]
    result = subprocess.run(
        ["dig", f"@{address}", name, "A", "+noall", "+answer", "+time=3", "+tries=1", *flags],
        check=True, capture_output=True, text=True, timeout=6,
    )
    answers = (line.split() for line in result.stdout.splitlines())
    return {fields[4] for fields in answers if len(fields) == 5 and fields[2:4] == ["IN", "A"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_name")
    parser.add_argument("expected_ipv4", type=ipaddress.IPv4Address)
    args = parser.parse_args()
    if not args.private_name.rstrip(".").endswith("." + DOMAIN):
        raise ValueError("The private probe must be in the split-DNS domain")

    plan = json.load(sys.stdin)
    suffix = plan["variables"]["magic_dns_suffix"]["value"].rstrip(".")
    addresses = planned_nameservers(plan)
    status = json.loads(subprocess.check_output(["tailscale", "status", "--json"], timeout=8))
    if addresses != online_nameservers(status, suffix):
        raise ValueError("The planned addresses differ from the two online tailnet peers")

    for address in sorted(addresses):
        for transport in ("+notcp", "+tcp"):
            if query(address, args.private_name, transport) != {str(args.expected_ipv4)}:
                raise ValueError(f"{address} {transport} returned an unexpected private DNS answer")
            public = query(address, "iana.org.", transport)
            if not public or not all(ipaddress.IPv4Address(value).is_global for value in public):
                raise ValueError(f"{address} {transport} did not return a public IPv4 answer")
    print("Both planned tailnet peers passed private and public DNS over UDP and TCP.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Split-DNS preflight failed: {exc}")

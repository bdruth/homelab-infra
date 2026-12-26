#!/usr/bin/env python3
"""Restore an inactive Keepalived peer after its DNS checks pass."""
import argparse
from dataclasses import dataclass
import socket
import subprocess
import time


PCT = "/usr/sbin/pct"
SYSTEMCTL = "/usr/bin/systemctl"
DIG = "/usr/bin/dig"


@dataclass(frozen=True)
class Peer:
    node: str
    guest_id: int
    hostname: str
    addresses: tuple[str, str]
    required_units: tuple[str, ...] = ("dnsdist.service", "tailscaled.service", "dbus.service")
    recovery_unit: str = "keepalived.service"
    port: int = 53
    record: str = "graylog-direct.cusack-ruth.name."
    answer: str = "asrock-nuc.cusack-ruth.name."


PEERS = {
    113: Peer("proxmox-main", 113, "dns-ha-1", ("192.168.7.12", "fd6a:f459:349e:1:be24:11ff:fe27:f683")),
    114: Peer("imac-pro-pve", 114, "dns-ha-2", ("192.168.7.13", "fd6a:f459:349e:1:be24:11ff:fe27:f682")),
}


def command(*args, timeout=6):
    return subprocess.check_output(args, text=True, timeout=timeout, stderr=subprocess.DEVNULL).strip()


def guest(peer, *args, timeout=6):
    return command(PCT, "exec", str(peer.guest_id), "--", *args, timeout=timeout)


def verify_identity(peer):
    if socket.gethostname().split(".", 1)[0] != peer.node:
        raise ValueError("command ran on the wrong Proxmox node")
    config = command(PCT, "config", str(peer.guest_id))
    names = [line.partition(":")[2].strip() for line in config.splitlines() if line.startswith("hostname:")]
    if names != [peer.hostname]:
        raise ValueError("unexpected container identity")


def units_active(peer, units):
    states = guest(peer, SYSTEMCTL, "show", "--value", "--property=ActiveState", *units)
    return states.split() == ["active"] * len(units)


def verify_dns(peer):
    if not units_active(peer, peer.required_units):
        raise RuntimeError("guest readiness units are not all active")
    for address in peer.addresses:
        for transport in ("+notcp", "+tcp"):
            answer = guest(peer, DIG, "+time=1", "+tries=1", "+short", transport,
                           "-p", str(peer.port), f"@{address}", peer.record, "CNAME")
            if answer != peer.answer:
                raise RuntimeError("direct guest DNS probe did not return the expected answer")


def watch(peer, *, recover, retry_seconds=120):
    verify_identity(peer)
    deadline = time.monotonic() + (retry_seconds if recover else 0)
    last_error = None
    while True:
        try:
            verify_dns(peer)
            active = units_active(peer, (peer.recovery_unit,))
            if active:
                print(f"guest={peer.guest_id} outcome=already-active", flush=True)
                return
            if not recover:
                raise RuntimeError("recovery unit is inactive")
            verify_identity(peer)
            guest(peer, SYSTEMCTL, "start", peer.recovery_unit, timeout=12)
            if not units_active(peer, (peer.recovery_unit,)):
                raise RuntimeError("recovery unit did not become active")
            verify_dns(peer)
            print(f"guest={peer.guest_id} outcome=restored", flush=True)
            return
        except (RuntimeError, subprocess.SubprocessError) as error:
            if not recover or time.monotonic() >= deadline:
                raise RuntimeError("could not verify guest DNS and recovery") from error
            current_error = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            if current_error != last_error:
                print(f"guest={peer.guest_id} outcome=deferred reason={current_error}", flush=True)
                last_error = current_error
            time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("guest_id", type=int, choices=PEERS)
    parser.add_argument("--recover", action="store_true", help="Start the inactive recovery unit when ready.")
    args = parser.parse_args()
    try:
        watch(PEERS[args.guest_id], recover=args.recover)
    except (RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"guest={args.guest_id} outcome=failed reason={error}\n")


if __name__ == "__main__":
    main()

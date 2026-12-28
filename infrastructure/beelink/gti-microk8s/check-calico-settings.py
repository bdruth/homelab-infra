#!/usr/bin/env python3
"""Verify the protected Calico settings during the GTi 3.33.1 rollout."""

import argparse
import json
from pathlib import Path

CANDIDATE_DEFAULTS = {
    "FelixConfiguration": {
        "nftablesFlowTableOffload": "Disabled",
        "nftablesMode": "Auto",
        "programClusterRoutes": "EnabledIPIPOnly",
    },
    "IPPool": {"assignmentMode": "Automatic"},
}


def read_snapshot(path):
    rows = json.loads(path.read_text())
    settings = {(row["kind"], row["uid"]): row["spec"] for row in rows}
    kinds = {kind for kind, _uid in settings}
    if len(rows) != len(settings) or kinds != CANDIDATE_DEFAULTS.keys():
        raise ValueError("Expected distinct FelixConfiguration and IPPool identities")
    return settings


def check_settings(before, after, candidate_proxy_mode):
    if before.keys() != after.keys():
        raise ValueError("Calico settings identities changed")

    if candidate_proxy_mode is not None:
        pools = [spec for (kind, _uid), spec in before.items() if kind == "IPPool"]
        if candidate_proxy_mode != "iptables" or any(
            pool.get("vxlanMode") != "Always" or pool.get("ipipMode") != "Never" for pool in pools
        ):
            raise ValueError("Candidate defaults require iptables kube-proxy and VXLAN-only pools")

    for identity, original in before.items():
        kind, _uid = identity
        expected = original.copy()
        if candidate_proxy_mode is not None:
            for field, default in CANDIDATE_DEFAULTS[kind].items():
                expected.setdefault(field, default)
        observed = after[identity]
        if expected != observed:
            changed = sorted(
                field for field in expected.keys() | observed.keys()
                if field not in expected or field not in observed or expected[field] != observed[field]
            )
            raise ValueError(f"Unexpected {kind} settings ({', '.join(changed)})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--candidate-proxy-mode", help="Live kube-proxy mode during the candidate check")
    args = parser.parse_args()
    try:
        check_settings(read_snapshot(args.before), read_snapshot(args.after), args.candidate_proxy_mode)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

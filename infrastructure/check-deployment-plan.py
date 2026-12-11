"""Reject saved deployment plans that would delete or replace a Proxmox guest."""

import json
import sys


GUEST_RESOURCE_TYPES = {
    "proxmox_lxc",
    "proxmox_vm_qemu",
    "proxmox_virtual_environment_container",
    "proxmox_virtual_environment_vm",
}


def deleted_guests(plan):
    if (
        plan["format_version"].partition(".")[0] != "1"
        or "configuration" not in plan
        or "planned_values" not in plan
        or plan.get("errored", False)
        or plan.get("complete") is False
    ):
        raise ValueError("expected a complete saved OpenTofu plan")

    for resource in plan.get("resource_changes", []):
        if (
            resource["mode"] == "managed"
            and resource["type"] in GUEST_RESOURCE_TYPES
            and "delete" in resource["change"]["actions"]
        ):
            yield resource["address"]


def main():
    try:
        blocked = list(deleted_guests(json.load(sys.stdin)))
    except (AttributeError, KeyError, TypeError, ValueError):
        print("Unable to validate the saved OpenTofu plan.", file=sys.stderr)
        return 1

    if blocked:
        print("Automatic deployment would delete or replace these Proxmox guests:", file=sys.stderr)
        for address in blocked:
            print(f"  {address}", file=sys.stderr)
        return 1

    print("Saved plan passed the Proxmox guest deletion and replacement check.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

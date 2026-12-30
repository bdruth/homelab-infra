"""Exercise the saved-plan safeguard through its deployment CLI."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


GUARD = Path(__file__).resolve().parents[2] / "infrastructure/check-deployment-plan.py"


class DeploymentPlanTest(unittest.TestCase):
    def setUp(self):
        self.resource = {
            "address": "proxmox_lxc.dns",
            "mode": "managed",
            "type": "proxmox_lxc",
            "change": {"actions": ["update"]},
        }
        self.plan = {
            "format_version": "1.2",
            "complete": True,
            "configuration": {},
            "planned_values": {},
            "resource_changes": [self.resource],
        }

    def check(self):
        return subprocess.run(
            [sys.executable, str(GUARD)],
            input=json.dumps(self.plan),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_accepts_an_in_place_guest_update(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_deletion_and_either_replacement_order_for_all_guest_types(self):
        guest_types = (
            "proxmox_lxc",
            "proxmox_vm_qemu",
            "proxmox_virtual_environment_container",
            "proxmox_virtual_environment_vm",
        )
        for guest_type in guest_types:
            for actions in (["delete"], ["delete", "create"], ["create", "delete"]):
                with self.subTest(guest_type=guest_type, actions=actions):
                    self.resource["type"] = guest_type
                    self.resource["address"] = f"{guest_type}.dns"
                    self.resource["change"]["actions"] = actions
                    result = self.check()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(self.resource["address"], result.stderr)

    def test_refuses_incomplete_saved_plans(self):
        self.plan["complete"] = False
        self.assertNotEqual(self.check().returncode, 0)

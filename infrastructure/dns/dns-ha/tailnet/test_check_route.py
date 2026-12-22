import copy
import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    "check_route", Path(__file__).with_name("check-route.py")
)
check_route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_route)


class SavedRoutePlanTest(unittest.TestCase):
    def setUp(self):
        self.before = {
            "id": check_route.DOMAIN,
            "domain": check_route.DOMAIN,
            "nameservers": ["100.100.51.20", "100.105.177.37"],
        }
        self.after = {
            **self.before,
            "nameservers": ["100.100.51.21", "100.105.177.37"],
        }
        self.resource = {
            "address": check_route.ROUTE,
            "mode": "managed",
            "values": self.after,
        }
        self.change = {
            "actions": ["update"],
            "before": self.before,
            "after": self.after,
            "after_unknown": {"nameservers": [False, False]},
        }
        self.plan = {
            "complete": True,
            "planned_values": {"root_module": {"resources": [self.resource]}},
            "resource_changes": [{**self.resource, "change": self.change}],
        }

    def test_accepts_known_in_place_address_update(self):
        self.assertEqual(
            {str(address) for address in check_route.planned_nameservers(self.plan)},
            set(self.after["nameservers"]),
        )

    def test_rejects_resource_replacement(self):
        self.change["actions"] = ["delete", "create"]
        with self.assertRaises(ValueError):
            check_route.planned_nameservers(self.plan)

    def test_rejects_identity_changes_and_unknown_addresses(self):
        for change in ({"after": {**self.after, "id": "other"}}, {"after_unknown": {"nameservers": [True]}}):
            with self.subTest(change=change):
                plan = copy.deepcopy(self.plan)
                plan["resource_changes"][0]["change"].update(change)
                with self.assertRaises(ValueError):
                    check_route.planned_nameservers(plan)

    def test_rejects_other_managed_resources_even_when_unchanged(self):
        resources = self.plan["planned_values"]["root_module"]["resources"]
        resources.append({**self.resource, "address": "tailscale_dns_split_nameservers.other"})
        with self.assertRaises(ValueError):
            check_route.planned_nameservers(self.plan)


if __name__ == "__main__":
    unittest.main()

"""Test the infrastructure deployment selector with encrypted Git fixtures."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SELECTOR = Path(__file__).resolve().parents[2] / "infrastructure/pihole-deployment-mode.py"
PIHOLE = "services/pihole/vars/main.yml"
NUT = "services/nut/defaults/main.yml"
INVENTORY = "services/inventory.yml"


class PiholeDeploymentTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repo = Path(scratch.name)
        self.git("init", "-q")
        self.git("crypt", "init")
        self.write(
            ".gitattributes",
            "services/**/*.yml filter=git-crypt diff=git-crypt\n",
        )
        self.write("requirements.yml", self.requirements("10.1.0"))
        for path in (PIHOLE, NUT):
            self.write(path, self.credentials("a"))
        self.write(INVENTORY, self.inventory("a"))
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def write(self, name, contents):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)

    def commit(self):
        self.git("add", "-A")
        self.git(
            "-c", "user.name=Test", "-c", "user.email=test@example.test",
            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
            "commit", "-qm", "fixture",
        )
        return self.git("rev-parse", "HEAD")

    def classify(self):
        self.commit()
        return subprocess.check_output(
            [sys.executable, str(SELECTOR), self.base], cwd=self.repo, text=True
        ).strip()

    @staticmethod
    def credentials(token):
        return f'pushover_token: "{token * 30}"\npushover_user_id: {"z" * 30}\n'

    @staticmethod
    def inventory(token):
        return (
            "all:\n  hosts:\n    gti:\n"
            f"      open_webui_watchdog_pushover_token: '{token * 30}'\n"
            f"      open_webui_watchdog_pushover_user: {'z' * 30}\n"
        )

    @staticmethod
    def requirements(aws_version, utils_version="6.0.0"):
        return (
            "---\ncollections:\n"
            f'  - name: amazon.aws\n    version: "=={aws_version}"\n'
            f'  - name: ansible.utils\n    version: "=={utils_version}"\n'
        )

    def test_pihole_token_rotation(self):
        self.write(PIHOLE, self.credentials("b"))
        self.assertEqual(self.classify(), "pihole-backup-notification")

    def test_shared_rotation(self):
        for path in (PIHOLE, NUT):
            self.write(path, self.credentials("b"))
        self.write(INVENTORY, self.inventory("b"))
        self.assertEqual(self.classify(), "pihole-backup-notification")

    def test_additional_pihole_setting_requires_dns_deployment(self):
        self.write(PIHOLE, self.credentials("b") + "s3_api_host_ip: 192.0.2.1\n")
        self.assertEqual(self.classify(), "dns-only")

    def test_other_inventory_setting_requires_full_deployment(self):
        self.write(PIHOLE, self.credentials("b"))
        self.write(INVENTORY, self.inventory("b") + "      ansible_user: root\n")
        self.assertEqual(self.classify(), "full")

    def test_dns_role_change_requires_dns_deployment(self):
        self.write(PIHOLE, self.credentials("b"))
        self.write("services/dnsdist/template", "changed")
        self.assertEqual(self.classify(), "dns-only")

    def test_unknown_credential_syntax_requires_dns_deployment(self):
        self.write(PIHOLE, self.credentials("short"))
        self.assertEqual(self.classify(), "dns-only")

    def test_combined_dns_changes_and_aws_collection_pin(self):
        self.write("infrastructure/dns/dns-ha/main.tf", "changed")
        self.write("services/pihole/backup.sh.j2", "changed")
        self.write(".gitea/workflows/dns-deployment-checks.yml", "changed")
        self.write("requirements.yml", self.requirements("12.2.0"))
        self.write(".gitea/ansible-collections.lock", "updated")
        self.assertEqual(self.classify(), "dns-only")

    def test_other_collection_change_preserves_full_deployment(self):
        self.write("services/dnsdist/template", "changed")
        self.write("requirements.yml", self.requirements("12.2.0", "7.0.0"))
        self.write(".gitea/ansible-collections.lock", "updated")
        self.assertEqual(self.classify(), "full")

    def test_shared_module_preserves_full_deployment(self):
        self.write("services/dnsdist/template", "changed")
        self.write("infrastructure/modules/shared.tf", "changed")
        self.assertEqual(self.classify(), "full")

    def test_unrelated_stack_preserves_full_deployment(self):
        self.write("services/pihole/backup.sh.j2", "changed")
        self.write("infrastructure/wakapi/main.tf", "changed")
        self.assertEqual(self.classify(), "full")

    def test_similar_service_name_preserves_full_deployment(self):
        self.write("services/pihole/backup.sh.j2", "changed")
        self.write("services/dnsdist-extra/template", "changed")
        self.assertEqual(self.classify(), "full")

    def test_support_files_alone_do_not_select_dns(self):
        self.write("deploy.sh", "changed")
        self.write("requirements.yml", self.requirements("12.2.0"))
        self.assertEqual(self.classify(), "full")

    def test_unrelated_credential_change_is_not_pihole_only(self):
        self.write(NUT, self.credentials("b"))
        self.assertEqual(self.classify(), "full")

    def test_unencrypted_candidate_is_rejected(self):
        self.write(".gitattributes", "*.yml !filter !diff\n")
        self.write(PIHOLE, self.credentials("b"))
        self.commit()
        # Keep the push range limited to the credential file.
        self.base = self.git("rev-parse", "HEAD")
        self.write(PIHOLE, self.credentials("c"))
        self.commit()
        result = subprocess.run(
            [sys.executable, str(SELECTOR), self.base], cwd=self.repo, capture_output=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"c" * 30, result.stderr)

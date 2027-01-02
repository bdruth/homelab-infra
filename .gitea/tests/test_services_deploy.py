"""Run with Python and PyYAML: python3 -m unittest discover -s .gitea/tests."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".gitea/workflows/services-deploy.yml"
INFRASTRUCTURE_WORKFLOW = ROOT / ".gitea/workflows/infrastructure-deploy.yml"
INCIDENT_BEFORE = "b75173c1789da9ff1e5e58c177d2ff6ce2c874be"
INCIDENT_AFTER = "8eb81513559a11a9f9d25198d54e75c51c3b781a"
PLAYBOOK = "services/agentsview/test-playbook.yml"


class ServicesDeploymentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = yaml.safe_load(WORKFLOW.read_text())
        cls.steps = workflow["jobs"]["services-deploy"]["steps"]
        cls.guard = next(step for step in cls.steps if step.get("id") == "check_changes")
        infrastructure = yaml.safe_load(INFRASTRUCTURE_WORKFLOW.read_text())
        cls.infrastructure_steps = infrastructure["jobs"]["infrastructure-deploy"]["steps"]
        cls.infrastructure_guard = next(
            step for step in cls.infrastructure_steps if step.get("id") == "scope"
        )

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repo = Path(scratch.name) / "repo"
        self.repo.mkdir()
        self.output = Path(scratch.name) / "output"

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def write(self, path):
        destination = self.repo / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(f"fixture for {path}\n")

    def commit(self, *paths):
        for path in paths:
            self.write(path)
        self.git("add", "-A")
        self.git(
            "-c", "user.name=Test", "-c", "user.email=test@example.test",
            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
            "commit", "-qm", "fixture",
        )
        return self.git("rev-parse", "HEAD")

    def fixture(self, *paths):
        self.git("init", "-q")
        return self.commit("README.md", PLAYBOOK, *paths)

    def classify(self, before, after, guard=None):
        self.output.write_text("")
        guard = self.guard if guard is None else guard
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", guard["run"]],
            cwd=self.repo,
            env=dict(os.environ, BEFORE_SHA=before, AFTER_SHA=after, GITHUB_OUTPUT=str(self.output)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.output.read_text(), result.stdout

    def test_incident_push(self):
        # The main ref's previous tip was three commits behind the incident tip.
        self.git("clone", "-q", "--shared", "--no-checkout", str(ROOT), ".")
        self.git("checkout", "-q", "--detach", INCIDENT_AFTER)
        changed = self.git("diff", "--name-only", INCIDENT_BEFORE, INCIDENT_AFTER).splitlines()
        self.assertIn("services/inventory.yml", changed)
        self.assertIn("services/infrastructure.yml", changed)
        self.assertEqual(self.git("rev-list", "--count", f"{INCIDENT_BEFORE}..{INCIDENT_AFTER}"), "3")
        output, message = self.classify(INCIDENT_BEFORE, INCIDENT_AFTER)
        self.assertEqual(output, "")
        self.assertIn("Deployment withheld", message)

    def test_one_role_with_docs_and_infrastructure_owned_service(self):
        before = self.fixture()
        after = self.commit(
            "services/agentsview/tasks/main.yml",
            "services/agentsview/README.md",
            "services/pihole/main.yml",
            "docs/install.md",
        )
        self.assertEqual(self.classify(before, after)[0], f"playbook={PLAYBOOK}\n")

    def test_each_role_from_the_master_playbook_can_deploy_individually(self):
        master = yaml.safe_load((ROOT / "services/infrastructure-test.yml").read_text())
        playbooks = [f"services/{play['import_playbook']}" for play in master]
        before = self.fixture(*(path for path in playbooks if path != PLAYBOOK))
        for playbook in playbooks:
            with self.subTest(playbook=playbook):
                self.git("checkout", "-q", "--detach", before)
                after = self.commit(str(Path(playbook).parent / "tasks/main.yml"))
                self.assertEqual(self.classify(before, after)[0], f"playbook={playbook}\n")

    def test_agentsview_collectors_do_not_select_the_nas_role(self):
        before = self.fixture("services/gitea/test-playbook.yml")
        after = self.commit(
            "services/agentsview/README.md", "services/agentsview/collectors.yml",
            "services/agentsview/collectors.hosts.yml", "services/agentsview/browser/desktop",
            "services/agentsview/cowork/extension/collector.js", "services/agentsview/web/sync.py",
            "services/agentsview/openwebui/deploy.yml", "infrastructure/agentsview-browser/main.tf",
            "services/agentsview/files/agentsview-ingestion.py", "services/agentsview/tests/test_ingestion.py",
        )
        self.assertEqual(self.classify(before, after)[0], "")
        after = self.commit("services/gitea/tasks/main.yml")
        self.assertEqual(self.classify(before, after)[0], "playbook=services/gitea/test-playbook.yml\n")

    def test_role_variable_examples_do_not_deploy(self):
        before = self.fixture()
        after = self.commit("services/agentsview/vars/main.example.yml")
        self.assertEqual(self.classify(before, after)[0], "")

    def test_role_variables_still_deploy_with_other_role_examples(self):
        before = self.fixture()
        after = self.commit(
            "services/agentsview/vars/main.yml",
            "services/nvidia-gpu/vars/main.example.yml",
        )
        self.assertEqual(self.classify(before, after)[0], f"playbook={PLAYBOOK}\n")

    def test_only_infrastructure_owned_services(self):
        before = self.fixture()
        after = self.commit("services/pihole/main.yml", "services/dnsdist/main.yml", "services/matterbridge/main.yml")
        self.assertEqual(self.classify(before, after)[0], "")

    def test_shared_change_in_earlier_commit(self):
        before = self.fixture()
        self.commit("services/inventory.yml")
        after = self.commit("services/agentsview/tasks/main.yml")
        output, message = self.classify(before, after)
        self.assertEqual(output, "")
        self.assertIn("shared deployment configuration", message)

    def test_toolchain_and_bundle_changes_verify_collections_without_deploying(self):
        before = self.fixture()
        for path in (
            "services-pkgx-deploy.sh", "requirements.yml",
            "setup-ansible.sh", "ansible-python-requirements.txt",
        ):
            with self.subTest(path=path):
                self.git("checkout", "-q", "--detach", before)
                after = self.commit(path)
                self.assertEqual(self.classify(before, after)[0], "verify_collections=true\n")
                after = self.commit("services/agentsview/README.md")
                self.assertEqual(self.classify(before, after)[0], "verify_collections=true\n")

    def test_infrastructure_bootstrap_change_runs_verification_only(self):
        before = self.fixture()
        after = self.commit(
            "pkgx-deploy.sh", "setup-ansible.sh", "ansible-python-requirements.txt",
            "services-pkgx-deploy.sh", ".gitea/workflows/services-deploy.yml",
            ".gitea/workflows/infrastructure-deploy.yml", ".gitea/tests/test_services_deploy.py",
            ".gitea/workflows/dns-deployment-checks.yml", ".gitea/workflows/yams-checks.yml",
            ".pre-commit-config.yaml",
        )
        self.assertEqual(self.classify(before, after, self.infrastructure_guard)[0], "deploy=false\n")
        self.assertEqual(self.classify(before, after)[0], "verify_collections=true\n")
        after = self.commit("services/pihole/tasks/main.yml")
        self.assertEqual(self.classify(before, after, self.infrastructure_guard)[0], "deploy=true\n")
        for step in self.infrastructure_steps:
            if {"GIT_CRYPT_KEY", "DEPLOY_SSH_PRIVATE_KEY"} & step.get("env", {}).keys():
                self.assertIn("steps.scope.outputs.deploy == 'true'", step["if"])

    def test_dns_pkgx_preserves_only_the_callers_remote_python(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            pkgx = work / "pkgx"
            pkgx.write_text(
                '#!/bin/bash\n'
                'while [[ $1 == pkgx@* || $1 == +* ]]; do shift; done\n'
                'export ANSIBLE_PYTHON_INTERPRETER=/controller/venv/bin/python\n'
                'exec "$@"\n'
            )
            deploy = work / "deploy.sh"
            deploy.write_text(
                '#!/bin/bash\n'
                'printf "%s\\n" "${ANSIBLE_PYTHON_INTERPRETER-unset}" "$@"\n'
            )
            for executable in (pkgx, deploy):
                executable.chmod(0o700)
            arguments = ["--pihole-backup-notification", "--locked-collections"]
            for interpreter in (None, "", "/usr/bin/python3", "auto_silent"):
                with self.subTest(interpreter=interpreter):
                    env = {**os.environ, "PATH": f"{work}{os.pathsep}{os.environ['PATH']}"}
                    env.pop("ANSIBLE_PYTHON_INTERPRETER", None)
                    if interpreter is not None:
                        env["ANSIBLE_PYTHON_INTERPRETER"] = interpreter
                    result = subprocess.check_output(
                        [ROOT / "pkgx-deploy.sh", *arguments], cwd=work, env=env, text=True,
                    )
                    expected = "unset" if interpreter is None else interpreter
                    self.assertEqual(result.splitlines(), [expected, *arguments])

    def test_root_dependencies_and_unlisted_services(self):
        before = self.fixture()
        for path in (
            "ansible.cfg", ".gitattributes", ".git-crypt/keys/default/example",
            ".gitea/ssh_known_hosts", "services/host_vars/test.yml", "services/agentsview-extra/main.yml",
        ):
            with self.subTest(path=path):
                self.git("checkout", "-q", "--detach", before)
                after = self.commit("services/agentsview/tasks/main.yml", path)
                self.assertEqual(self.classify(before, after)[0], "")

    def test_cross_role_rename_withholds_deployment(self):
        source = "services/agentsview/settings.yml"
        before = self.fixture(source, "services/gitea/test-playbook.yml")
        self.git("mv", source, "services/gitea/settings.yml")
        output, message = self.classify(before, self.commit())
        self.assertEqual(output, "")
        self.assertIn("more than one deployment role", message)

    def test_missing_or_symlinked_test_playbook(self):
        before = self.fixture()
        playbook = self.repo / PLAYBOOK
        playbook.unlink()
        after = self.commit("services/agentsview/tasks/main.yml")
        self.assertEqual(self.classify(before, after)[0], "")
        playbook.symlink_to("../../README.md")
        self.assertEqual(self.classify(before, self.commit())[0], "")

    def test_unverifiable_ranges(self):
        before = self.fixture()
        after = self.commit("services/agentsview/tasks/main.yml")
        self.git("checkout", "-q", "--detach", before)
        divergent = self.commit("services/agentsview/README.md")
        self.git("checkout", "-q", "--detach", after)
        ranges = (
            ("", after), ("0" * 40, after), ("f" * 40, after),
            (before, ""), (after, after), (divergent, after),
        )
        for base, tip in ranges:
            with self.subTest(base=base, tip=tip):
                self.assertEqual(self.classify(base, tip)[0], "")
        self.git("checkout", "-q", "--detach", before)
        self.assertEqual(self.classify(before, after)[0], "")

    def test_deploy_and_credentials_are_gated(self):
        guard_position = self.steps.index(self.guard)
        deploy = [step for step in self.steps if step.get("name") == "deploy-changed-role"]
        self.assertEqual(len(deploy), 1)
        self.assertIn('--playbook="$PLAYBOOK"', deploy[0]["run"])
        self.assertEqual(deploy[0]["env"]["PLAYBOOK"], "${{ steps.check_changes.outputs.playbook }}")
        for step in self.steps:
            if step in deploy or {"GIT_CRYPT_KEY", "DEPLOY_SSH_PRIVATE_KEY"} & step.get("env", {}).keys():
                self.assertGreater(self.steps.index(step), guard_position)
                self.assertIn("steps.check_changes.outputs.playbook != ''", step["if"])


if __name__ == "__main__":
    unittest.main()

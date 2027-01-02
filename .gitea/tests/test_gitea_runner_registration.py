"""Run the real Ansible role against an isolated Docker command fixture."""

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "services/gitea-act-runner"
TOKEN = "fixture-only-provisioning-token"
IDENTITY = b'{"id":123,"name":"fixture","token":"fixture-runner-identity"}\n'
FAKE_DOCKER = """#!/usr/bin/env python3
import os
from pathlib import Path
import stat
import sys

args = sys.argv[1:]
root = Path(os.environ["RUNNER_FIXTURE_ROOT"])
token = "fixture-only-provisioning-token"
assert not any(token in word for word in args)
assert "GITEA_RUNNER_REGISTRATION_TOKEN" not in os.environ
if args[:2] == ["network", "create"]:
    print("fixture-network")
elif args[:2] == ["compose", "config"]:
    content = Path("docker-compose.yml").read_text()
    assert "GITEA_RUNNER_REGISTRATION_TOKEN" not in content
    assert token not in content
    if args[2:] == ["--hash=gitea-act-runner"]:
        print("gitea-act-runner fixture-hash")
elif args[0] == "ps":
    if not any("config-hash" in word for word in args) or (root / "started").exists():
        print("gitea-act-runner")
elif args == ["compose", "up", "-d"]:
    assert (root / "data/.runner").stat().st_size > 0
    (root / "started").touch()
elif args[:2] == ["compose", "run"]:
    (root / "attempted-registration").touch()
    assert all(flag in args for flag in ["--rm", "--no-deps", "-T", "--no-interactive"])
    assert args[args.index("--entrypoint") + 1] == "gitea-runner"
    token_path, mount, mode = args[args.index("--volume") + 1].split(":")
    assert Path(token_path).parent == Path("/run")
    assert Path(token_path).name.startswith(".gitea-runner-registration-")
    assert Path(token_path).stat().st_mode & 0o777 == 0o600
    assert Path(token_path).stat().st_uid == 0
    assert mount == args[args.index("--token-file") + 1]
    assert mode == "ro" and Path(token_path).read_text() == token
    if os.getenv("RUNNER_FIXTURE_FAIL") == "1":
        sys.exit(2)
    record = root / "data/.runner"
    record.write_text('{"id":456,"name":"fixture","token":"created-fixture-identity"}')
    record.chmod(0o600)
elif args[:2] == ["inspect", "--format"]:
    assert "GITEA_RUNNER_REGISTRATION_TOKEN" in args[2]
    if os.getenv("RUNNER_FIXTURE_EXPOSED") == "1":
        print("present")
else:
    sys.exit(64)
"""


class RunnerRegistrationTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.runner = self.root / "runner"
        (self.runner / "data").mkdir(parents=True)
        self.registration = self.runner / "data/.runner"
        executable = self.root / "bin"
        executable.mkdir()
        docker = executable / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(0o755)
        sudo = executable / "sudo"
        sudo.write_text('#!/bin/sh\nexec "$@"\n')
        sudo.chmod(0o755)
        role = self.root / "roles/gitea-act-runner"
        for directory in ("tasks", "templates"):
            shutil.copytree(ROLE / directory, role / directory)
        self.play = self.root / "test.json"
        self.play.write_text(json.dumps([{
            "hosts": "localhost",
            "gather_facts": False,
            "connection": "local",
            "vars": {
                "gitea_act_runner_dir": str(self.runner),
                "gitea_act_runner_version": "fixture",
                "gitea_act_runner_job_network": "fixture-network",
                "gitea_act_runner_job_network_dns": [],
                "gitea_act_runner_registration_token": TOKEN,
                "gitea_act_runner_instance_url": "https://runner.invalid/",
                "gitea_act_runner_labels": "ubuntu-latest:docker://fixture",
            },
            "roles": ["gitea-act-runner"],
            "tasks": [{"ansible.builtin.import_tasks": str(role / "tasks/test.yml")}],
        }]))
        self.environment = {
            **os.environ,
            "PATH": f"{executable}:{os.environ['PATH']}",
            "ANSIBLE_ROLES_PATH": str(role.parent),
            "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-temp"),
            "RUNNER_FIXTURE_ROOT": str(self.runner),
        }

    def run_role(self, *args, **overrides):
        process = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", str(self.play), *args],
            cwd=self.root,
            env={**self.environment, **overrides},
            capture_output=True,
            text=True,
            timeout=65,
            check=False,
        )
        self.assertNotIn(TOKEN, process.stdout + process.stderr)
        self.assertEqual(list(Path("/run").glob(".gitea-runner-registration-*")), [])
        return process

    def seed_registration(self):
        self.registration.write_bytes(IDENTITY)
        self.registration.chmod(0o600)

    def test_existing_runner_keeps_its_identity(self):
        self.seed_registration()
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.registration.read_bytes(), IDENTITY)
        self.assertFalse((self.runner / "attempted-registration").exists())

    def test_first_install_registers_once_and_converges(self):
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue((self.runner / "attempted-registration").is_file())
        (self.runner / "attempted-registration").unlink()
        saved = self.registration.read_bytes()
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.registration.read_bytes(), saved)
        self.assertFalse((self.runner / "attempted-registration").exists())

    def test_failed_registration_never_starts_daemon(self):
        result = self.run_role(RUNNER_FIXTURE_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.runner / "attempted-registration").is_file())
        self.assertFalse((self.runner / "started").exists())

    def test_concurrent_registration_never_runs_a_second_one(self):
        with (self.runner / ".registration.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.runner / "attempted-registration").exists())
        self.assertFalse((self.runner / "started").exists())

    def test_invalid_existing_registration_is_not_replaced(self):
        self.registration.touch()
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be a nonempty regular file", result.stdout)
        self.assertEqual(self.registration.stat().st_size, 0)
        self.assertFalse((self.runner / "attempted-registration").exists())

    def test_validation_rejects_stale_provisioning_environment(self):
        self.seed_registration()
        result = self.run_role(RUNNER_FIXTURE_EXPOSED="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("still exposes a provisioning variable", result.stdout)


if __name__ == "__main__":
    unittest.main()

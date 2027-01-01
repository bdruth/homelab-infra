"""Exercise the CT104 sender with a simulated destination and backup stream."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


BACKUP = Path(__file__).resolve().parents[2] / "infrastructure/proxmox-hosts/imac-pro-pve/agentsview-backup"
GIB = 1024**3


class CapacityWarningTests(unittest.TestCase):
    def setUp(self):
        self.stage = tempfile.TemporaryDirectory()
        self.addCleanup(self.stage.cleanup)
        root = Path(self.stage.name)
        self.trace = root / "trace"
        self.env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", BACKUP_TEST_TRACE=str(self.trace))
        self.shim(root, "ssh", """printf '%s\n' "${@: -1}" >> "$BACKUP_TEST_TRACE"
case "${@: -1}" in
  '/bin/bash -s -- '*) bash -s -- "$BACKUP_TEST_STAGE" "$BACKUP_TEST_STAGE" ;;
  'mountpoint -q '*) exit 0 ;;
  'umask 077; cat '*) cat >/dev/null ;;
  'zstd -tq '*|'ls -1t '*) exit 0 ;;
  *) exit 1 ;;
esac
""")
        self.shim(root, "mountpoint", 'exit "${BACKUP_TEST_MOUNT_STATUS:-0}"')
        self.shim(root, "df", 'printf "Avail\\n%s\\n" "$BACKUP_TEST_BYTES"')
        self.shim(root, "find", 'printf "%s\\n" "$BACKUP_TEST_ARCHIVES"')
        self.shim(root, "vzdump", 'printf "vzdump\\n" >> "$BACKUP_TEST_TRACE"; printf "fixture"')
        self.env["BACKUP_TEST_STAGE"] = str(root)

    @staticmethod
    def shim(folder, name, body):
        file = folder / name
        file.write_text("#!/usr/bin/env bash\n" + body + "\n", encoding="utf-8")
        file.chmod(0o700)

    def run_backup(self, *args, available, sizes=(23 * GIB, 29 * GIB), mounted=True):
        self.env.update(
            BACKUP_TEST_BYTES=str(available),
            BACKUP_TEST_ARCHIVES="\n".join(map(str, sizes)),
            BACKUP_TEST_MOUNT_STATUS="0" if mounted else "1",
        )
        return subprocess.run(["bash", str(BACKUP), *args], env=self.env, capture_output=True, text=True, check=False)

    def test_warns_at_one_byte_below_reserve_plus_largest(self):
        result = self.run_backup("--capacity-only", available=93 * GIB - 1)
        self.assertEqual(result.returncode, 0)
        self.assertIn("WARNING:", result.stderr)
        self.assertIn(f"largest_archive_bytes={29 * GIB}", result.stdout)
        self.assertEqual(len(self.trace.read_text().splitlines()), 1)

    def test_exact_boundary_does_not_warn(self):
        result = self.run_backup("--capacity-only", available=93 * GIB)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_no_retained_archive_reports_unknown_estimate(self):
        result = self.run_backup("--capacity-only", available=100 * GIB, sizes=())
        self.assertEqual(result.returncode, 0)
        self.assertIn("No retained CT104 archive", result.stderr)

    def test_missing_mount_fails_the_read_only_check(self):
        result = self.run_backup("--capacity-only", available=100 * GIB, mounted=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.trace.read_text().splitlines()), 1)

    def test_normal_backup_still_verifies_and_publishes_after_warning(self):
        result = self.run_backup(available=81 * GIB)
        self.assertEqual(result.returncode, 0)
        self.assertIn("WARNING:", result.stderr)
        trace = self.trace.read_text().splitlines()
        self.assertIn("vzdump", trace[2:4])
        self.assertTrue(any(line.startswith("umask 077; cat ") for line in trace[2:4]))
        self.assertTrue(trace[4].startswith("zstd -tq "))
        self.assertTrue(trace[5].startswith("ls -1t "))


if __name__ == "__main__":
    unittest.main()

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
        self.mount = root / "mount"
        self.dest = self.mount / "proxmox-backup-pilot" / "agentsview-nightly"
        self.dest.mkdir(parents=True)
        self.env = dict(
            os.environ,
            PATH=f"{root}:{os.environ['PATH']}",
            BACKUP_TEST_TRACE=str(self.trace),
            BACKUP_TEST_MOUNT=str(self.mount),
        )
        self.shim(root, "ssh", """eval "set -- ${@: -1}"
[[ "$1" == /bin/bash && "$2" == -c ]] || exit 2
script=$3
disk=$5
export BACKUP_TEST_UUID=$6
working=$7
shift 7
case "$script" in
  *'install -d '*) phase=prepare ;;
  *'available=$(df '*) phase=capacity; set -- "$BACKUP_TEST_MOUNT/${1#"$disk"/}" ;;
  *'cat > "$1.part"'*) phase=archive ;;
  *'zstd -tq '*) phase=verify ;;
  *'ls -1t '*) phase=retention ;;
  *'rm -f -- "$1.part"'*) phase=cleanup ;;
  *) exit 2 ;;
esac
relative=${working#"$disk"}
export BACKUP_TEST_PHASE=$phase
printf '%s\\n' "$phase" >> "$BACKUP_TEST_TRACE"
exec /bin/bash -c "$script" fixture "$BACKUP_TEST_MOUNT" "$BACKUP_TEST_UUID" "$BACKUP_TEST_MOUNT$relative" "$@"
""")
        self.shim(root, "findmnt", """test "$BACKUP_TEST_MOUNT_STATUS" = 0 || exit 1
if [[ "$BACKUP_TEST_PHASE" == "$BACKUP_TEST_WRONG_VOLUME_PHASE" ]]; then
  printf 'replacement-volume 8:9\\n'
else
  printf '%s 8:1\\n' "$BACKUP_TEST_UUID"
fi
""")
        self.shim(root, "stat", """if [[ "$BACKUP_TEST_PHASE" == "$BACKUP_TEST_WRONG_DEVICE_PHASE" ]]; then
  printf '8:9\\n'
else
  printf '8:1\\n'
fi
""")
        self.shim(root, "df", 'printf "Avail\\n%s\\n" "$BACKUP_TEST_BYTES"')
        self.shim(root, "find", 'printf "%s\\n" "$BACKUP_TEST_ARCHIVES"')
        self.shim(root, "vzdump", 'printf "fixture"')
        self.shim(root, "zstd", 'test -s "$2"')

    @staticmethod
    def shim(folder, name, body):
        file = folder / name
        file.write_text("#!/usr/bin/env bash\n" + body + "\n", encoding="utf-8")
        file.chmod(0o700)

    def run_backup(
        self, *args, available, sizes=(23 * GIB, 29 * GIB), mounted=True, wrong_volume="", wrong_device=""
    ):
        self.env.update(
            BACKUP_TEST_BYTES=str(available),
            BACKUP_TEST_ARCHIVES="\n".join(map(str, sizes)),
            BACKUP_TEST_MOUNT_STATUS="0" if mounted else "1",
            BACKUP_TEST_WRONG_VOLUME_PHASE=wrong_volume,
            BACKUP_TEST_WRONG_DEVICE_PHASE=wrong_device,
        )
        return subprocess.run(["bash", str(BACKUP), *args], env=self.env, capture_output=True, text=True, check=False)

    def test_warns_at_one_byte_below_reserve_plus_largest(self):
        result = self.run_backup("--capacity-only", available=93 * GIB - 1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING:", result.stderr)
        self.assertIn(f"largest_archive_bytes={29 * GIB}", result.stdout)
        self.assertEqual(self.trace.read_text().splitlines(), ["capacity"])

    def test_exact_boundary_does_not_warn(self):
        result = self.run_backup("--capacity-only", available=93 * GIB)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_no_retained_archive_reports_unknown_estimate(self):
        result = self.run_backup("--capacity-only", available=100 * GIB, sizes=())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No retained CT104 archive", result.stderr)

    def test_missing_mount_fails_the_read_only_check(self):
        result = self.run_backup("--capacity-only", available=100 * GIB, mounted=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.trace.read_text().splitlines(), ["capacity"])

    def test_normal_backup_still_verifies_and_publishes_after_warning(self):
        result = self.run_backup(available=81 * GIB)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING:", result.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), ["prepare", "capacity", "archive", "verify", "retention"])
        archive, = self.dest.glob("*.tar.zst")
        self.assertEqual(archive.read_bytes(), b"fixture")
        self.assertFalse(list(self.dest.glob("*.part")))

    def test_replacement_mount_cannot_receive_the_stream(self):
        result = self.run_backup(available=100 * GIB, wrong_volume="archive")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("destination is not on the backup filesystem", result.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), ["prepare", "capacity", "archive", "cleanup"])
        self.assertFalse(list(self.dest.iterdir()))

    def test_wrong_working_directory_device_cannot_publish(self):
        result = self.run_backup(available=100 * GIB, wrong_device="verify")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.trace.read_text().splitlines(), ["prepare", "capacity", "archive", "verify", "cleanup"])
        self.assertFalse(list(self.dest.iterdir()))

    def test_cleanup_refuses_on_a_replacement_volume(self):
        result = self.run_backup(available=100 * GIB, wrong_device="verify", wrong_volume="cleanup")
        self.assertNotEqual(result.returncode, 0)
        partial, = self.dest.glob("*.part")
        self.assertEqual(partial.read_bytes(), b"fixture")

    def test_terminal_retention_refuses_to_delete_on_a_replacement_volume(self):
        for stamp in range(1, 8):
            (self.dest / f"vzdump-lxc-104-2026010{stamp}-000000.tar.zst").write_bytes(b"retained")
        result = self.run_backup(available=100 * GIB, wrong_volume="retention")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(list(self.dest.glob("*.tar.zst"))), 8)
        self.assertFalse(list(self.dest.glob("*.part")))


if __name__ == "__main__":
    unittest.main()

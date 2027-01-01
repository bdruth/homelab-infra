from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BACKUP = (
    Path(__file__).resolve().parents[2]
    / "infrastructure/proxmox-hosts/proxmox-main/ct113-backup/proxmox-ct113-backup"
)
MINIMUM_AVAILABLE = 90194313216
NEXT_CHECK = "reached the next backup check"


class CT113BackupCapacityTest(unittest.TestCase):
    def run_backup(self, available, df_status=0):
        with tempfile.TemporaryDirectory() as directory:
            bin_dir = Path(directory)
            commands = {
                "hostname": "printf '%s\\n' proxmox-main",
                "id": "printf '%s\\n' 0",
                "findmnt": "printf '%s\\n' f39ac8b4-7319-42ec-b12e-dd3d4d98a85f",
                "df": 'printf "Available\\n%s\\n" "$AVAILABLE_BYTES"\nexit "$DF_STATUS"',
                "pvesm": f"printf '%s\\n' '{NEXT_CHECK}' >&2\nexit 9",
                "vgs": "printf '%s\\n' 0",
            }
            for name, body in commands.items():
                command = bin_dir / name
                command.write_text("#!/bin/sh\n" + body + "\n")
                command.chmod(0o700)
            (bin_dir / "awk").symlink_to(shutil.which("awk"))
            return subprocess.run(
                ["/bin/bash", BACKUP],
                env={
                    "PATH": directory,
                    "AVAILABLE_BYTES": str(available),
                    "DF_STATUS": str(df_status),
                },
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )

    def test_capacity_below_floor_reports_both_values_and_refuses(self):
        available = MINIMUM_AVAILABLE - 1
        result = self.run_backup(available)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(
            result.stderr,
            f"CT113 backup capacity refused: available_bytes={available} "
            f"minimum_bytes={MINIMUM_AVAILABLE}\n",
        )

    def test_exact_floor_continues_to_next_check(self):
        result = self.run_backup(MINIMUM_AVAILABLE)
        self.assertEqual(
            result.stdout,
            f"CT113 backup capacity passed: available_bytes={MINIMUM_AVAILABLE} "
            f"minimum_bytes={MINIMUM_AVAILABLE}\n",
        )
        self.assertEqual(result.stderr, NEXT_CHECK + "\n")

    def test_unreadable_or_malformed_space_refuses_without_backup(self):
        for available, status in (("", 0), ("invalid", 0), (MINIMUM_AVAILABLE, 1)):
            with self.subTest(available=available, df_status=status):
                result = self.run_backup(available, status)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertEqual(
                    result.stderr,
                    "CT113 backup capacity unavailable: could not measure destination space\n",
                )


if __name__ == "__main__":
    unittest.main()

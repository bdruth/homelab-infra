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


class CT113BackupInventoryTest(unittest.TestCase):
    def run_fixture(self, script, commands, **environment):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "backup"
            fixture.write_text(script.replace("/run/lock/homelab-ct113-capture.lock", str(root / "capture.lock")))
            for name, body in commands.items():
                command = root / name
                command.write_text("#!/bin/sh\n" + body + "\n")
                command.chmod(0o700)
            for name in ("awk", "grep"):
                if name not in commands:
                    (root / name).symlink_to(shutil.which(name))
            return subprocess.run(
                ["/bin/bash", fixture],
                env={"PATH": directory, **environment},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )

    def run_preflight(self, origins="", config="rootfs: local:113/vm-113-disk-0.raw", **statuses):
        return self.run_fixture(
            BACKUP.read_text(),
            {
                "hostname": "printf '%s\\n' proxmox-main",
                "id": "printf '%s\\n' 0",
                "findmnt": """case "$1" in
                    -rn) printf '%s\\n' f39ac8b4-7319-42ec-b12e-dd3d4d98a85f ;;
                    -no) printf '%s\\n' /dev/mapper/proxmox--main--vg-var ;;
                esac""",
                "df": f"printf 'Available\\n%s\\n' {MINIMUM_AVAILABLE}",
                "pvesm": "printf '%s\\n' /var/lib/vz/images/113/vm-113-disk-0.raw",
                "vgs": "printf '%s\\n' 8589934592",
                "cat": "printf '%s\\n' 'full avg10=0.00 avg60=0.00 avg300=0.00 total=0'",
                "stat": """case "$2" in
                    %s) printf '%s\\n' 4294967296 ;;
                    %u) printf '%s\\n' 0 ;;
                    %F:%a:%u:%g) printf '%s\\n' directory:700:0:0 ;;
                esac""",
                "pct": """case "$1" in
                    status) printf '%s\\n' 'status: running' ;;
                    config) printf '%s\\n' "$CONFIG"; exit "$CONFIG_STATUS" ;;
                esac""",
                "pvecm": "printf '%s\\n' 'Quorate: Yes'",
                "realpath": 'printf "%s\\n" "$2"',
                "flock": 'exit "$LOCK_STATUS"',
                "lvs": 'printf "%s\\n" "$ORIGINS"; exit "$ORIGIN_STATUS"',
                "mktemp": "printf '%s\\n' 'reached capture setup' >&2; exit 78",
            },
            CONFIG=config,
            ORIGINS=origins,
            CONFIG_STATUS=statuses.get("config_status", "0"),
            ORIGIN_STATUS=statuses.get("origin_status", "0"),
            LOCK_STATUS=statuses.get("lock_status", "0"),
        )

    def test_clean_source_reaches_capture_setup(self):
        result = self.run_preflight(origins="  other-origin ")
        self.assertEqual(result.returncode, 78)
        self.assertEqual(result.stderr, "reached capture setup\n")

    def test_existing_source_snapshot_refuses_before_capture(self):
        result = self.run_preflight(origins="  other-origin\n  var  ")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "CT113 backup refused: unexpected match in source snapshot origins\n")

    def test_unsupported_guest_configuration_refuses_before_capture(self):
        for entry in ("mp0: /example", "hookscript: snippet", "lock: backup", "lxc.mount.entry: source target"):
            with self.subTest(entry=entry):
                result = self.run_preflight(config=f"hostname: primary-dns\n{entry}")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, "CT113 backup refused: unexpected match in guest configuration\n")

    def test_unreadable_preflight_inventory_refuses_before_capture(self):
        for status_name, inspection in (
            ("origin_status", "source snapshot origins"),
            ("config_status", "guest configuration"),
        ):
            with self.subTest(inspection=inspection):
                result = self.run_preflight(**{status_name: "5"})
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, f"CT113 backup refused: could not read {inspection}\n")

    def test_capture_lock_refuses_before_copy_setup(self):
        result = self.run_preflight(lock_status="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")

    def run_cleanup_check(self, volumes, status="0", matcher_failure=False):
        source = BACKUP.read_text()
        prefix = source.split("[[ $(hostname)", 1)[0]
        cleanup_start = source.rindex('lvremove -y "$device" 9>&- >> "$receipt/lvm.log" 2>&1\n')
        cleanup_guard = source[cleanup_start:].split('ct_pid > "$receipt/pid.after"', 1)[0]
        commands = {
            "lvremove": "exit 0",
            "lvs": 'printf "%s\\n" "$VOLUMES"; exit "$LVS_STATUS"',
        }
        if matcher_failure:
            commands["grep"] = "exit 2"
        return self.run_fixture(
            prefix + 'receipt=.\nname=ct113_backup_fixture\ndevice=/dev/mock\n'
            + cleanup_guard.replace('>> "$receipt/lvm.log"', '>/dev/null')
            + 'printf "%s\\n" "reached post-capture verification"\n',
            commands,
            VOLUMES=volumes,
            LVS_STATUS=status,
        )

    def test_absent_exact_snapshot_proceeds_to_post_capture_verification(self):
        result = self.run_cleanup_check("  var\n  ct113_backup_fixture_other ")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "reached post-capture verification\n")

    def test_remaining_snapshot_refuses_before_publication(self):
        result = self.run_cleanup_check("  var\n  ct113_backup_fixture ")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "CT113 backup refused: unexpected match in snapshot cleanup inventory\n")

    def test_unreadable_cleanup_inventory_refuses_before_publication(self):
        result = self.run_cleanup_check("var", status="5")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "CT113 backup refused: could not read snapshot cleanup inventory\n")

    def test_failed_matcher_refuses_before_publication(self):
        result = self.run_cleanup_check("var", matcher_failure=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "CT113 backup refused: could not inspect snapshot cleanup inventory\n")

if __name__ == "__main__":
    unittest.main()

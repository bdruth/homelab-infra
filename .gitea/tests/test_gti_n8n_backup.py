"""Exercise n8n backup capacity reporting at the receiver entry point."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SENDER = ROOT / "infrastructure/proxmox-hosts/proxmox-main/gti-n8n-backup/gti-n8n-backup"
RESERVE = 64 * 1024**3
LARGEST = 8192


class CapacityTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.disk = root / "disk"
        self.destination = self.disk / "proxmox-backup-pilot/gti-n8n-offhost"
        self.destination.mkdir(parents=True, mode=0o700)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "streams"
        self.script = root / "sender"
        original = SENDER.read_text()
        self.assertEqual(original.count("disk=/mnt/$disk_uuid"), 1)
        self.script.write_text(original.replace("disk=/mnt/$disk_uuid", f"disk={self.disk}"))
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", STREAMS=str(self.log))
        self.mock("findmnt", 'test "${WRONG_DISK:-0}" = 0 && printf "%s\\n" "f39ac8b4-7319-42ec-b12e-dd3d4d98a85f"')
        self.mock("stat", 'case "$2" in %d) echo 5;; *) echo 0:700;; esac')
        self.mock("df", 'printf "Avail\\n%s\\n" "$AVAILABLE"')
        self.mock(
            "du",
            'test "${FAIL_DU:-0}" = 0; shift 4; for path; do '
            'case "$path" in *20260101*) size=8192;; *) size=4096;; esac; '
            'printf "%s\\t%s\\n" "$size" "$path"; done',
        )
        self.mock("ssh", 'for stream; do :; done; echo "$stream" >> "$STREAMS"; echo "$stream"')
        self.mock("zstd", 'case "$1" in -tq) test -s "$3";; *) cat > "$4";; esac')

    def mock(self, name, source):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + source + "\n")
        path.chmod(0o700)

    def retained(self):
        for day in ("20260101", "20260102"):
            (self.destination / f"nightly-{day}T101500Z").mkdir()

    def invoke(self, mode, available, **overrides):
        return subprocess.run(
            ["bash", str(self.script), mode],
            env={**self.env, "AVAILABLE": str(available), **overrides},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_exact_headroom_is_sufficient_and_read_only(self):
        self.retained()
        before = sorted(self.destination.iterdir())
        result = self.invoke("capacity", RESERVE + LARGEST)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"largest_generation_bytes={LARGEST}", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual(before, sorted(self.destination.iterdir()))
        self.assertFalse(self.log.exists())

    def test_insufficient_headroom_warns_and_still_publishes(self):
        self.retained()
        result = self.invoke("pull", RESERVE + LARGEST - 1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("below the", result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["n8n", "email_triage_shadow", "globals", "files"])
        self.assertLess(result.stdout.index("capacity check"), result.stdout.index("Receiving"))
        (manifest,) = self.destination.glob("nightly-*/SHA256SUMS")
        subprocess.run(["sha256sum", "-c", "--quiet", manifest.name], cwd=manifest.parent, check=True)

    def test_first_run_reports_missing_estimate(self):
        result = self.invoke("capacity", RESERVE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("largest_generation_bytes=0", result.stdout)
        self.assertIn("No retained", result.stderr)
        self.assertFalse(self.log.exists())

    def test_failed_capacity_measurement_still_publishes(self):
        self.retained()
        result = self.invoke("pull", RESERVE, FAIL_DU="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("capacity could not be measured", result.stderr)
        self.assertEqual(len(self.log.read_text().splitlines()), 4)

    def test_wrong_disk_rejects_capacity_and_pull(self):
        for mode in ("capacity", "pull"):
            with self.subTest(mode=mode):
                result = self.invoke(mode, RESERVE, WRONG_DISK="1")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("disk or destination permissions are invalid", result.stderr)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()

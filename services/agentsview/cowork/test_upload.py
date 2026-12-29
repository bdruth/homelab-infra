"""Use local rsync only. Substitute the destination before invoking the script."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from test_receiver import fixture


class UploadTest(unittest.TestCase):
    def test_private_identity_and_symlinks_stay_local(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "data"
            dest = root / "test-target"
            source.mkdir()
            dest.mkdir()
            fixture(source)
            key = source / "id_ed25519"
            key.write_text("synthetic only")
            (source / "sessions/secret.jsonl").symlink_to(key)
            (source / "sessions/temp_file").write_text("incomplete")
            (dest / "kept").write_text("history")
            shell = Path(__file__).with_name("upload.sh").read_text()
            self.assertEqual(shell.count("avcowork@192.168.7.58:."), 1)
            local = shell.replace("avcowork@192.168.7.58:.", '"$TEST_TARGET"')
            subprocess.run(["/bin/sh", "-c", local], check=True, cwd=source,
                           env={**os.environ, "TEST_TARGET": str(dest)})
            self.assertEqual(sorted(f.name for f in dest.rglob("*") if f.is_file()),
                             sorted(["kept", "status.json", "organization"] +
                                    [f.name for f in source.rglob("local_*.json")] +
                                    [f.name for f in source.rglob("cloud/*.jsonl")]))
            self.assertFalse(any(f.is_symlink() for f in dest.rglob("*")))
            self.assertEqual((dest / "status.json").stat().st_mode & 0o777, 0o640)
            self.assertEqual((dest / "sessions").stat().st_mode & 0o777, 0o750)


if __name__ == "__main__":
    unittest.main()

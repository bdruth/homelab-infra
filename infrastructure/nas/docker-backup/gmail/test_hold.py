"""Exercise the Gmail backup hold against a synthetic clock and entrypoint."""

from datetime import datetime
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

SOURCE = Path(__file__).with_name("wait-for-regular-start.sh")
ZONE = "America/Chicago"
SLOT = int(datetime(2026, 12, 30, 2, tzinfo=ZoneInfo(ZONE)).timestamp())


class StartupHoldTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clock = self.root / "clock"
        self.launch = self.root / "launch"
        self.sleeps = self.root / "sleeps"
        self.wrapper = self.root / "hold.sh"
        source = SOURCE.read_text()
        self.assertEqual(source.count("entrypoint=/entrypoint.sh"), 1)
        self.wrapper.write_text(source.replace(
            "entrypoint=/entrypoint.sh", 'entrypoint="$FIXTURE/entrypoint"'
        ))
        self.write_program("date", """
if sys.argv[1:] == ["+%s"]:
    print((root / "clock").read_text())
else:
    assert sys.argv[1] == "-d" and sys.argv[3] == "+%T"
    stamp = int(sys.argv[2].removeprefix("@"))
    print(datetime.fromtimestamp(stamp, ZoneInfo(os.environ["TZ"])).strftime("%H:%M:%S"))
""")
        self.write_program("sleep", """
delay = int(sys.argv[1])
clock = root / "clock"
clock.write_text(str(int(clock.read_text()) + delay))
with (root / "sleeps").open("a") as output:
    print(delay, file=output)
""")
        self.write_program("entrypoint", """
with (root / "launch").open("a") as output:
    print((root / "clock").read_text(), *sys.argv[1:], file=output)
""")

    def write_program(self, name, body):
        path = self.root / name
        path.write_text(
            "#!/bin/sh\n"
            f"exec {shlex.quote(sys.executable)} - \"$@\" <<'PYTHON'\n"
            "import os, sys\n"
            "from datetime import datetime\n"
            "from pathlib import Path\n"
            "from zoneinfo import ZoneInfo\n"
            'root = Path(os.environ["FIXTURE"])\n'
            f"{body}PYTHON\n"
        )
        path.chmod(0o700)

    def launch_wrapper(self, now, target, *args):
        self.clock.write_text(str(now))
        self.launch.unlink(missing_ok=True)
        self.sleeps.unlink(missing_ok=True)
        env = dict(os.environ, PATH=f"{self.root}{os.pathsep}{os.environ['PATH']}",
                   FIXTURE=str(self.root), TZ=ZONE)
        if target is None:
            env.pop("GYB_FIRST_START_EPOCH", None)
        else:
            env["GYB_FIRST_START_EPOCH"] = str(target)
        return subprocess.run(["/bin/sh", str(self.wrapper), *args], env=env,
                              capture_output=True, timeout=8, check=False)

    def test_waits_for_the_regular_slot(self):
        result = self.launch_wrapper(SLOT - 125, SLOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sleeps.read_text().splitlines(), ["60", "60", "5"])
        self.assertEqual(self.launch.read_text().splitlines(), [str(SLOT)])

    def test_rejects_invalid_or_nonregular_start_times(self):
        for target in (None, "bad", 0, SLOT + 1, SLOT + 3 * 86400):
            with self.subTest(target=target):
                result = self.launch_wrapper(SLOT - 5, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.launch.exists())
                self.assertFalse(self.sleeps.exists())

    def test_explicit_command_preserves_original_entrypoint(self):
        result = self.launch_wrapper(SLOT - 125, None, "--short-version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.launch.read_text().splitlines(), [f"{SLOT - 125} --short-version"])
        self.assertFalse(self.sleeps.exists())


if __name__ == "__main__":
    unittest.main()

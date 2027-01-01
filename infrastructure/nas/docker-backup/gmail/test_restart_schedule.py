from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import build_scheduled_entrypoint
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Chicago")
SCRIPT = Path(__file__).resolve().with_name("claim-regular-slot.sh")


def epoch(year, month, day, hour=2, minute=0, second=0):
    return int(datetime(year, month, day, hour, minute, second, tzinfo=TZ).timestamp())


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        date_bin = shutil.which("gdate") or shutil.which("date")
        self.root.joinpath("date").symlink_to(date_bin)
        sync = self.root / "sync"
        sync.write_text('#!/bin/sh\nexit "${FIXTURE_SYNC_EXIT:-0}"\n')
        sync.chmod(0o700)
        self.seat = self.root / "seat"
        self.seat.mkdir(mode=0o700)
        self.env = {**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}"}

    def request(self, now, expected=0, seat=None):
        result = subprocess.run(["/bin/sh", str(SCRIPT), str(now), str(seat or self.seat)],
                                env=self.env, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, expected)
        return result.stdout.strip()

    def test_after_midnight_restart_waits_until_the_regular_slot(self):
        self.assertEqual(self.request(epoch(2027, 1, 1, 0, 40)), f"wait {epoch(2027, 1, 1)}")
        self.assertEqual(list(self.seat.iterdir()), [])

    def test_restart_does_not_replay_claim(self):
        self.assertEqual(self.request(epoch(2027, 1, 1)), f"claimed {epoch(2027, 1, 1)}")
        self.assertEqual(self.request(epoch(2027, 1, 1, 2, 1)), f"wait {epoch(2027, 1, 2)}")
        self.assertEqual(self.request(epoch(2027, 1, 2)), f"claimed {epoch(2027, 1, 2)}")

    def test_race_has_one_winner_and_leaves_other_seat_independent(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.request, [epoch(2027, 1, 1)] * 8))
        self.assertEqual(results.count(f"claimed {epoch(2027, 1, 1)}"), 1)
        self.assertEqual(results.count(f"wait {epoch(2027, 1, 2)}"), 7)
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(self.request(epoch(2027, 1, 1), seat=other), f"claimed {epoch(2027, 1, 1)}")

    def test_late_start_never_claims_past_slot(self):
        self.assertEqual(self.request(epoch(2027, 1, 1, 2, 2)), f"wait {epoch(2027, 1, 2)}")
        self.assertEqual(list(self.seat.iterdir()), [])

    def test_spring_gap_skips_nonexistent_slot(self):
        self.assertEqual(self.request(epoch(2027, 3, 14, 0)), f"wait {epoch(2027, 3, 15)}")

    def test_fall_slot_is_two_am_local(self):
        self.assertEqual(self.request(epoch(2027, 11, 7, 0)), f"wait {epoch(2027, 11, 7)}")

    def test_flush_failure_does_not_release_a_backup_or_allow_replay(self):
        self.env["FIXTURE_SYNC_EXIT"] = "1"
        self.request(epoch(2027, 1, 1), expected=1)
        self.env["FIXTURE_SYNC_EXIT"] = "0"
        self.assertEqual(self.request(epoch(2027, 1, 1, 2, 1)), f"wait {epoch(2027, 1, 2)}")

    def test_malformed_marker_fails_closed(self):
        (self.seat / "2027-01-01").write_text("")
        self.request(epoch(2027, 1, 1), expected=1)



def synthetic_entrypoint():
    """Use the pinned source layout with an inert fake GYB command."""
    lines = [""] * 30
    lines[0] = "#!/bin/bash"
    lines[10:13] = ['if [ "$#" -gt 0 ]; then', '  exec /opt/gyb/gyb "$@"', "fi"]
    lines[15:22] = [
        'EMAIL=$GYB_EMAIL',
        "while true; do",
        '    echo "[gyb] starting backup of $EMAIL at $(date)"',
        '    /opt/gyb/gyb --email "$EMAIL" --action backup --config-folder "$GYB_CONFIG"',
        "    rc=$?",
        '    echo "[gyb] backup finished at $(date), exit=$rc"',
        '    if [ "$rc" -ne 0 ]; then',
    ]
    lines[22:24] = ['        echo "fixture notification marker"', "    fi"]
    lines[24:29] = ['    obsolete=1'] * 5
    lines[29] = "done"
    return ("\n".join(lines) + "\n").encode()


class EntrypointTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.slot = epoch(2027, 1, 1)
        self.audit = self.root / "backup-audit"
        self.audit.write_text("")
        self.clock = self.root / "clock"
        self.state = self.root / "state"
        self.state.mkdir()
        self.sleep_log = self.root / "sleep-audit"
        self.sleep_log.write_text("")
        self.signal_log = self.root / "signal-audit"
        self.write_tool("date", f'''
native={shlex.quote(shutil.which("gdate") or shutil.which("date"))}
case "$*" in
    "+%s") cat "$FIXTURE_CLOCK";;
    "") "$native" -d "@$(cat "$FIXTURE_CLOCK")";;
    *) "$native" "$@";;
esac
''')
        self.write_tool("sync", 'exit 0')
        self.write_tool("sleep", '''
printf '%s\n' "$1" >> "$FIXTURE_SLEEPS"
if [ "${FIXTURE_WAIT_SIGNAL:-}" = yes ]; then
    trap 'echo terminated >> "$FIXTURE_SIGNALS"; exit 143' TERM
    while :; do /bin/sleep 1; done
fi
test "$FIXTURE_WAIT" = yes && test ! -s "$FIXTURE_BACKUPS" || exit 99
echo "$(($(cat "$FIXTURE_CLOCK") + $1))" > "$FIXTURE_CLOCK"
''')
        self.write_tool("gyb", '''
case "${1:-}" in
    --version) printf 'fixture version\n'; exit 0 ;;
esac
case " $* " in
    *" --email test@example.invalid --action backup "*) ;;
    *) exit 88 ;;
esac
if [ "${FIXTURE_BACKUP_SIGNAL:-}" = yes ]; then
    trap 'echo backup_terminated >> "$FIXTURE_SIGNALS"; exit 143' TERM
    printf '%s\n' "$(cat "$FIXTURE_CLOCK")" >> "$FIXTURE_BACKUPS"
    while :; do /bin/sleep 1; done
fi
printf '%s\n' "$(cat "$FIXTURE_CLOCK")" >> "$FIXTURE_BACKUPS"
exit "$FIXTURE_EXIT"
''')
        source = synthetic_entrypoint()
        digest = sha256(source).hexdigest()
        with patch.object(build_scheduled_entrypoint, "SOURCE_DIGEST", digest):
            output = build_scheduled_entrypoint.build(source)
        self.assertNotIn("obsolete=1", output)
        self.entrypoint = self.root / "entrypoint.sh"
        self.entrypoint.write_text(output.replace(
            "/opt/gyb/gyb", shlex.quote(str(self.bin / "gyb"))
        ).replace(
            "/cutover/claim-regular-slot.sh", shlex.quote(str(SCRIPT))
        ).replace(
            "/cutover/schedule", shlex.quote(str(self.state))
        ))
        self.env = {
            **os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FIXTURE_CLOCK": str(self.clock), "FIXTURE_BACKUPS": str(self.audit),
            "FIXTURE_SLEEPS": str(self.sleep_log), "FIXTURE_SIGNALS": str(self.signal_log),
            "FIXTURE_WAIT": "no", "FIXTURE_EXIT": "0", "GYB_EMAIL": "test@example.invalid",
            "GYB_CONFIG": str(self.root),
        }

    def write_tool(self, name, source):
        tool = self.bin / name
        tool.write_text("#!/bin/sh\n" + source)
        tool.chmod(0o700)

    def invoke(self, now, *args, **overrides):
        self.clock.write_text(str(now) + "\n")
        return subprocess.run(
            ["/bin/bash", str(self.entrypoint), *args], env={**self.env, **overrides},
            text=True, capture_output=True, timeout=8, check=False,
        )

    def interrupt_after(self, ready_file, **overrides):
        with subprocess.Popen(
            ["/bin/bash", str(self.entrypoint)], env={**self.env, **overrides}, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as running:
            deadline = time.monotonic() + 5
            while not ready_file.stat().st_size and time.monotonic() < deadline:
                time.sleep(0.02)
            running.terminate()
            running.communicate(timeout=5)
            self.assertEqual(running.returncode, 143)

    def test_unrecognized_source_is_refused(self):
        with self.assertRaisesRegex(ValueError, "unrecognized GYB entrypoint"):
            build_scheduled_entrypoint.build(b"unexpected")

    def test_midnight_docker_restart_waits_without_backup(self):
        self.invoke(self.slot-80*60)
        self.assertEqual(self.audit.read_text(), "")
        self.assertEqual(self.sleep_log.read_text(), "60\n")

    def test_regular_job_and_same_slot_restart(self):
        result = self.invoke(self.slot-1, FIXTURE_WAIT="yes")
        self.assertEqual(self.audit.read_text(), f"{self.slot}\n")
        self.assertIn("sleeping 1440 minutes until next run", result.stdout)
        self.invoke(self.slot+12)
        self.assertEqual(self.audit.read_text(), f"{self.slot}\n")

    def test_failed_attempt_is_not_replayed_by_a_restart(self):
        result = self.invoke(self.slot, FIXTURE_EXIT="4")
        self.assertIn("exit=4", result.stdout)
        self.assertIn("fixture notification marker", result.stdout)
        self.invoke(self.slot+30)
        self.assertEqual(self.audit.read_text(), f"{self.slot}\n")

    def test_shutdown_during_hold_signals_the_child_without_backup(self):
        self.clock.write_text(str(self.slot-80*60) + "\n")
        self.interrupt_after(self.sleep_log, FIXTURE_WAIT_SIGNAL="yes")
        self.assertEqual(self.signal_log.read_text(), "terminated\n")
        self.assertEqual(self.audit.read_text(), "")

    def test_interrupted_backup_is_not_replayed_in_the_same_slot(self):
        self.clock.write_text(str(self.slot) + "\n")
        self.interrupt_after(self.audit, FIXTURE_BACKUP_SIGNAL="yes")
        self.assertEqual(self.signal_log.read_text(), "backup_terminated\n")
        self.invoke(self.slot+1)
        self.assertEqual(self.audit.read_text(), f"{self.slot}\n")

    def test_explicit_arguments_keep_the_image_cli(self):
        result = self.invoke(self.slot-80*60, "--version")
        self.assertEqual(result.stdout, "fixture version\n")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.audit.read_text(), "")
        self.assertEqual(list(self.state.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

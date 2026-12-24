"""Root-only, compare-before-write operations for the Ansible-managed backup cron."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys

STATE = Path("/var/lib/homelab/s3-writer-pause")
CRON = "/usr/bin/crontab"
PROC = Path("/proc")
MARKER = b"#Ansible: Backup pihole configuration"
BACKUP = b"/root/backup.sh"
SCHEDULE = re.compile(rb"^\*/15 \* \* \* \* /root/backup\.sh[ \t]*>[ \t]*/tmp/backup\.log 2>&1 \|\| curl -s --config /root/\.pihole-backup-notification$")


def need(test, message):
    if not test:
        raise RuntimeError(message)


def fingerprint(content):
    return None if content is None else hashlib.sha256(content).hexdigest()


def crontab(*args, content=None):
    return subprocess.run(
        [CRON, "-u", "root", *args], input=content, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"}, timeout=15,
    )


def read():
    result = crontab("-l")
    if result.returncode == 0:
        return result.stdout
    if result.returncode == 1 and result.stderr.strip() == b"no crontab for root":
        return None
    raise RuntimeError("unable to read root crontab")


def without_backup(content):
    lines = (content or b"").splitlines(keepends=True)
    markers = [i for i, line in enumerate(lines) if line.rstrip(b"\n") == MARKER]
    matches = [i for i, line in enumerate(lines) if BACKUP in line and not line.lstrip().startswith(b"#")]
    if not markers and not matches:
        return content, False
    need(len(markers) == len(matches) == 1 and matches[0] == markers[0] + 1,
         "expected one managed backup entry")
    line = lines[matches[0]].strip()
    need(SCHEDULE.fullmatch(line), "unexpected backup cron command")
    position = markers[0]
    return b"".join(lines[:position] + lines[position + 2:]), True


def active_backups():
    active = []
    for process in PROC.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            argv = (process / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            continue
        if any(argument == BACKUP or argument.startswith(BACKUP + b" ") for argument in argv):
            active.append(int(process.name))
    return sorted(active)


def observe():
    content = read()
    fenced, enabled = without_backup(content)
    return {"enabled": enabled, "sha256": fingerprint(content), "paused_sha256": fingerprint(fenced),
            "backup_pids": active_backups()}


def capture(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


@contextlib.contextmanager
def state_lock():
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    info = STATE.stat()
    need(info.st_uid == os.geteuid() and (info.st_mode & 0o077) == 0 and not STATE.is_symlink(),
         "cron rollback directory is not private")
    fd = os.open(STATE / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def install(original, replacement):
    need(crontab("-n", "-", content=replacement).returncode == 0, "replacement cron failed syntax check")
    need(read() == original, "root crontab changed before writing")
    need(crontab("-", content=replacement).returncode == 0, "crontab update failed")
    need(read() == replacement, "updated root crontab did not match")


def pause(transaction, expected):
    with state_lock():
        original = read()
        need(fingerprint(original) == expected, "Blue cron changed after preflight")
        fenced, enabled = without_backup(original)
        need(enabled, "managed Blue backup entry is missing")
        root = STATE / transaction
        root.mkdir()
        capture(root / "original.cron", original)
        capture(root / "paused.cron", fenced)
        for path in (root, STATE):
            directory = os.open(path, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        install(original, fenced)
        return observe()


def restore(transaction, expected):
    with state_lock():
        root = STATE / transaction
        current = read()
        if not root.exists():
            need(fingerprint(current) == expected, "missing rollback data and root cron changed")
            return observe()
        before_path = root / "original.cron"
        after_path = root / "paused.cron"
        # An interrupted checkpoint cannot have installed the paused cron yet.
        if not before_path.exists() or not after_path.exists():
            need(fingerprint(current) == expected, "incomplete rollback data and root cron changed")
            return observe()
        previous = before_path.read_bytes()
        paused = after_path.read_bytes()
        need(fingerprint(previous) == expected and without_backup(previous) == (paused, True),
             "cron rollback checkpoint differs")
        if current != previous:
            need(current == paused, "root crontab has unrelated edits; rollback refused")
            install(paused, previous)
        return observe()


def main():
    need(os.geteuid() == 0, "root authority is required")
    args = sys.argv[1:]
    if args == ["observe"]:
        print(json.dumps(observe()))
        return
    need(len(args) == 3 and args[0] in ("pause", "restore"), "expected observe, pause or restore")
    action, transaction, expected = args
    need(re.fullmatch(r"[0-9a-f]{32}", transaction) and re.fullmatch(r"[0-9a-f]{64}", expected),
         "invalid cron transaction")
    print(json.dumps({"pause": pause, "restore": restore}[action](transaction, expected)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Pi-hole cron operation failed: {error}", file=sys.stderr)
        sys.exit(1)

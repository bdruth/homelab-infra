#!/usr/bin/env python3
"""Keep bounded diagnostic metadata for the Synology AgentsView container."""

from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


PROJECT = 'agentsview-pilot'
SERVICE = 'agentsview'
ACTIONS = {
    'die', 'kill', 'oom', 'restart', 'start', 'stop',
    'health_status: healthy', 'health_status: unhealthy',
}
MAX_LOG_BYTES = 1024 * 1024
REPLAY_SECONDS = 2


def diagnostic(event):
    """Return only the allowlisted fields, even if Docker adds new labels."""
    if not isinstance(event, dict) or event.get('Type') != 'container':
        return None
    action = event.get('Action')
    actor = event.get('Actor', {})
    attributes = actor.get('Attributes', {})
    container = actor.get('ID', '')
    stamp = event.get('timeNano')
    if (action not in ACTIONS or type(stamp) is not int or stamp <= 0
            or not re.fullmatch(r'[0-9a-f]{64}', container)
            or attributes.get('com.docker.compose.project') != PROJECT
            or attributes.get('com.docker.compose.service') != SERVICE):
        return None

    record = {'time_ns': stamp, 'container': container, 'action': action}
    for source, target in (('exitCode', 'exit_code'), ('signal', 'signal')):
        value = attributes.get(source, '')
        if isinstance(value, str) and re.fullmatch(r'\d{1,4}|SIG[A-Z0-9]{1,12}', value):
            record[target] = value
    return record


def event_key(record):
    return record['time_ns'], record['container'], record['action']


def read_history(paths):
    recent = deque(maxlen=256)
    for path in paths:
        if not path.exists():
            continue
        with path.open('rb') as stream:
            for line in stream:
                try:
                    recent.append(event_key(json.loads(line)))
                except (KeyError, TypeError, ValueError, UnicodeError):
                    continue
    return recent


def append_record(current, previous, record):
    line = (json.dumps(record, sort_keys=True) + '\n').encode()
    if current.exists() and current.stat().st_size + len(line) + 1 > MAX_LOG_BYTES:
        current.replace(previous)
    with current.open('a+b') as stream:
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b'\n':
                stream.write(b'\n')
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def capture(directory, docker):
    current = directory / 'events.jsonl'
    previous = directory / 'events.jsonl.1'
    recent = read_history((previous, current))
    now = int(time.time())
    last = max((key[0] // 1_000_000_000 for key in recent), default=now - 600)
    since = max(0, min(now, last) - REPLAY_SECONDS)
    command = [
        docker, 'events', '--since', str(since), '--format', '{{json .}}',
        '--filter', 'type=container',
        '--filter', 'label=com.docker.compose.project=' + PROJECT,
        '--filter', 'label=com.docker.compose.service=' + SERVICE,
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as child:
        try:
            for raw in child.stdout:
                try:
                    record = diagnostic(json.loads(raw))
                except (AttributeError, TypeError, ValueError, UnicodeError):
                    continue
                if record is None:
                    continue
                key = event_key(record)
                if key not in recent:
                    append_record(current, previous, record)
                    recent.append(key)
            return child.wait()
        finally:
            if child.poll() is None:
                child.terminate()


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(capture(Path('/var/log/agentsview'), '/usr/local/bin/docker'))

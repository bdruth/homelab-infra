"""Add the single export route to the host's existing private gateway on stdin."""
from pathlib import Path
import sys

source = sys.stdin.buffer.read()
anchor = b'        location /api {'
route = Path(__file__).with_name('gateway.conf').read_bytes()
if source.count(anchor) != 1 or b'/api/export/view/' in source or b'appflowy-pdf:' in source:
    raise SystemExit('Expected one API location and no existing PDF route')
sys.stdout.buffer.write(source.replace(anchor, route + b'\n' + anchor))

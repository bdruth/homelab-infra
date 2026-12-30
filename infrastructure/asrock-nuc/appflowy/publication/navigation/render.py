"""Insert the public navigation locations into a private Asrock gateway."""
import argparse
from pathlib import Path
import re
import sys
import textwrap
from uuid import UUID

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("general", type=UUID)
args = parser.parse_args()
source = sys.stdin.read()
anchor = '        # AppFlowy Web\n        location / {\n            proxy_pass $appflowy_web_backend;'
if (not re.fullmatch(r"[A-Za-z0-9_-]+", args.namespace)
        or f"/api/workspace/v2/published/{args.namespace}/" not in source
        or source.count(anchor) != 1 or ".public-v1.js" in source
        or "BEGIN APPFLOWY STORAGE MAINTENANCE" in source):
    parser.error("Expected the Public namespace and unmodified Web route outside maintenance")
snippet = Path(__file__).with_name('gateway.conf.in').read_text()
snippet = snippet.replace('@NAMESPACE@', args.namespace).replace('@GENERAL@', str(args.general))
sys.stdout.write(source.replace(anchor, textwrap.indent(snippet, '        ') + '\n' + anchor))

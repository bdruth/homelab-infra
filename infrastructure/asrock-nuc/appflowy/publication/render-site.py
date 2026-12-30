"""Render the private reader or migrate the single-page gateway via stdin."""
import argparse
from ipaddress import IPv4Address
from pathlib import Path
import re
import sys
import textwrap

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("--reader-dns", type=IPv4Address)
args = parser.parse_args()
if not re.fullmatch(r"[A-Za-z0-9_-]+", args.namespace):
    parser.error("Expected a single namespace")
if args.reader_dns:
    source = (HERE / "nginx.conf.in").read_text()
    sys.stdout.write(source.replace("@NAMESPACE@", args.namespace)
                     .replace("@CONTAINER_DNS@", str(args.reader_dns)))
else:
    source = sys.stdin.read()
    route = (HERE / "gateway.conf.in").read_text().replace("@NAMESPACE@", args.namespace)
    prefix = "/api/workspace/v2/published/"
    original = re.compile(
        r"(?m)^(?:        # Serve the verified 2026 publication only while Cloud confirms it is public\.\n)?"
        + r"        location = " + re.escape(prefix + args.namespace)
        + r"/[A-Za-z0-9._~-]+/snapshot \{\n[^{}]+^        \}$")
    match = original.search(source)
    if (source.count(prefix) != 1 or not match or
            "set $snapshot_reader http://appflowy-publish:8080;" not in match[0] or
            "BEGIN APPFLOWY STORAGE MAINTENANCE" in source):
        parser.error("Expected the original single-page reader route outside maintenance")
    sys.stdout.write(source[:match.start()] + textwrap.indent(route.rstrip(), "        ")
                     + source[match.end():])

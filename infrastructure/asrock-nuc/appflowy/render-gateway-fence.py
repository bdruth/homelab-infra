"""Render an admission-only Nginx configuration from the verified gateway config."""
import re
import sys

source = sys.stdin.read()
listener = re.compile(r"(?m)^([ \t]+)listen 443 ssl;[ \t]*$")
# Allow only the exact legacy location or the reader's bounded namespace rule.
snapshot = re.compile(
    r"(?m)^[ \t]*location (?:= ("
    r"/api/workspace/v2/published/[A-Za-z0-9._~-]+/[A-Za-z0-9._~-]+/snapshot"
    r')|~ "(\^/api/workspace/v2/published/[A-Za-z0-9_-]+/'
    + re.escape("[A-Za-z0-9._~-]+/snapshot$") + r')")[ \t]*\{[ \t]*$'
)
servers = list(re.finditer(r"(?m)^[ \t]*server[ \t]*\{[ \t]*$", source))
if len(listener.findall(source)) != 1 or len(snapshot.findall(source)) != 1:
    raise SystemExit("Expected one gateway HTTPS listener and one recognized publication route")
if "BEGIN APPFLOWY STORAGE MAINTENANCE" in source:
    raise SystemExit("The input already contains the storage fence")
listen = listener.search(source)
publication = snapshot.search(source)
if not servers or not any(server.end() < listen.start() for server in servers):
    raise SystemExit("The HTTPS listener has no enclosing server")
if not listen.end() < publication.start():
    raise SystemExit("The publication route must follow the gateway listeners")
if any(listen.end() < server.start() < publication.start() for server in servers):
    raise SystemExit("The publication route is in a different server")
prefix = listen.group(1)
path, pattern = publication.groups()
condition = f'!= "{path}"' if path else f'!~ "{pattern}"'
rule = (
    f"\n{prefix}# BEGIN APPFLOWY STORAGE MAINTENANCE"
    f'\n{prefix}if ($uri {condition}) {{ return 503; }}'
    f"\n{prefix}if ($request_method !~ ^(GET|HEAD)$) {{ return 503; }}"
    f"\n{prefix}# END APPFLOWY STORAGE MAINTENANCE"
)
sys.stdout.write(source[:listen.end()] + rule + source[listen.end():])

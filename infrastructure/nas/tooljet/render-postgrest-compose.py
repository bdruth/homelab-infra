#!/usr/bin/env python3
"""Replace ToolJet's existing PostgREST service with the private definition."""

from pathlib import Path
import re
import sys


def main() -> None:
    template = Path(__file__).with_name("postgrest.compose.yaml").read_bytes()
    header = b"---\nservices:\n"
    if not template.startswith(header + b"  postgrest:\n"):
        raise SystemExit("Expected a single PostgREST service fragment")
    source = sys.stdin.buffer.read()
    matches = list(re.finditer(rb"(?m)^  postgrest:[ \t]*\r?\n", source))
    if len(matches) != 1:
        raise SystemExit("Expected exactly one existing PostgREST service")
    match = matches[0]
    next_section = re.search(rb"(?m)^(?:\S|  \S)", source[match.end():])
    end = match.end() + next_section.start() if next_section else len(source)
    sys.stdout.buffer.write(source[:match.start()] + template[len(header):] + source[end:])


if __name__ == "__main__":
    main()

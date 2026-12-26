#!/usr/bin/env python3
"""Render a signal-safe entrypoint from the tested GoTrue vendor script."""

import hashlib
import sys


def main() -> None:
    source = sys.stdin.buffer.read()
    expected = "310225f71cfbe4e4f6483e1196b87b87dfcb283765e8472660e2c341ee07450b"
    if hashlib.sha256(source).hexdigest() != expected:
        raise SystemExit("GoTrue vendor entrypoint has changed")
    body, last_line, end = source.rsplit(b"\n", 2)
    if last_line != b"./auth" or end:
        raise SystemExit("Unexpected GoTrue vendor entrypoint tail")
    sys.stdout.buffer.write(body + b"\nexec ./auth\n")


if __name__ == "__main__":
    main()

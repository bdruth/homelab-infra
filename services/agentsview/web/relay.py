#!/usr/bin/python3
"""Forced SSH command. Forward only AgentsView native messaging frames."""
import json
import os
from pathlib import Path
import select
import socket
import struct
import sys
import uuid

SOCKET = "/run/agentsview-browser.sock"
PIN = Path("/var/lib/avcowork/organization")


def receive(stream):
    header = stream.read(4)
    if len(header) != 4:
        raise EOFError
    length, = struct.unpack("<I", header)
    if not 0 < length <= 64 * 1024 * 1024:
        raise ValueError
    body = stream.read(length)
    if len(body) != length:
        raise EOFError
    return json.loads(body)


def send(stream, obj):
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    stream.write(struct.pack("<I", len(data)))
    stream.write(data)
    stream.flush()


def personal_only(reply, pin):
    # AgentsView otherwise fetches every organization with chat access.
    if reply.get("status") != 200:
        return
    try:
        with pin.open() as f:
            org = str(uuid.UUID(f.read(64).strip()))
        rows = [row for row in json.loads(reply["body"])
                if row["uuid"] == org and "chat" in row["capabilities"]]
        if len(rows) != 1:
            raise ValueError
        reply["body"] = json.dumps(rows)
    except (OSError, ValueError, KeyError, TypeError):
        reply.update(status=403, error="Personal Claude organization unavailable", body="")


def relay(conn, reader, writer, pin=PIN):
    # Each platform fetch waits for its response. Detect browser shutdown
    # between requests too, or a stale connection blocks reconnection.
    with conn.makefile("rb") as source, conn.makefile("wb") as target:
        while True:
            ready, _, _ = select.select([conn, reader], [], [])
            if reader in ready:
                return
            request = receive(source)
            if request["version"] != 2 or request["platform"] not in {"chatgpt", "claude-ai"}:
                raise ValueError
            send(writer, request)
            reply = receive(reader)
            if reply["id"] != request["id"] or reply["version"] != 2:
                raise ValueError
            if request["platform"] == "claude-ai" and request["path"] == "/api/organizations":
                personal_only(reply, pin)
            send(target, reply)


if __name__ == "__main__":
    if os.getenv("SSH_ORIGINAL_COMMAND") != "chrome-host":
        sys.exit(1)
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(SOCKET)
            relay(client, sys.stdin.buffer, sys.stdout.buffer)
    except (EOFError, OSError, KeyError, ValueError, TypeError):
        sys.exit(1)

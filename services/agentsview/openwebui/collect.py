#!/usr/bin/python3
"""Read one Open WebUI 0.14 account and publish a Claude-compatible project."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from urllib.request import urlopen
import uuid


PROJECT = "-open-webui"
DATABASE = Path("/opt/open-webui/data/webui.db")
STATE = Path("/var/lib/agentsview-openwebui")
NAMESPACE = uuid.UUID("c7c7dd42-5cf0-4462-80f2-eb65c990dc9b")


def message_text(row):
    # Output-only responses do not populate content. Exclude reasoning, raw tool
    # arguments/results and attachment bytes. Never substitute them for text.
    content = json.loads(row["content"] or "null")
    if isinstance(content, str) and content.strip():
        return content
    if isinstance(content, list):
        content = [part.get("text") for part in content if part.get("type") in ("text", "input_text", "output_text")]
        if any(content):
            return "\n".join(filter(None, content))
    output = json.loads(row["output"] or "null") or []
    return "\n".join(
        part["text"] for block in output if block.get("type") == "message"
        for part in block.get("content", []) if part.get("type") in ("text", "output_text") and part.get("text")
    )


def transcript(chat, rows):
    """Walk the visible branch back to its root. Fail closed on a broken chain."""
    session = uuid.uuid5(NAMESPACE, chat["user_id"] + "/" + chat["id"])
    by_id = {row["id"].removeprefix(chat["id"] + "-"): row for row in rows}
    branch = []
    key = chat["current_message_id"]
    while key:
        row = by_id.pop(key)  # Duplicate visit or missing parent is invalid.
        branch.append((key, row))
        key = row["parent_id"]

    lines = []
    parent = None
    for key, row in reversed(branch):
        role = row["role"]
        if role not in ("assistant", "user"):
            continue
        text = message_text(row)
        if not text.strip():
            continue
        msg = {"role": role, "content": text}
        if role == "assistant" and row["model_id"]:
            msg["model"] = row["model_id"]
        ident = str(uuid.uuid5(session, key))
        lines.append({
            "type": role, "sessionId": str(session), "uuid": ident, "parentUuid": parent,
            "cwd": "/open-webui", "timestamp": datetime.fromtimestamp(row["created_at"], timezone.utc).isoformat(),
            "message": msg,
        })
        parent = ident
    if lines and chat["title"]:
        lines.append({"type": "custom-title", "sessionId": str(session), "customTitle": chat["title"]})
    data = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
    return str(session), data.encode()


def replace(path, data):
    # Set a distinct whole-second mtime even for rapid, equal-length edits.
    try:
        previous = path.stat()
        if previous.st_size == len(data) and path.read_bytes() == data:
            return False
    except FileNotFoundError:
        previous = None
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            if previous and int(previous.st_mtime) >= int(tmp.stat().st_mtime):
                changed = int(previous.st_mtime) + 1
                os.utime(tmp, (changed, changed))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return True


def collect(database, owner, root=None):
    counts = dict(chats=0, exported=0, changed=0, empty=0, errors=0)
    if root:
        project = root / PROJECT
        project.mkdir(exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM user WHERE id = ? AND archived_at IS NULL", (owner,)).fetchone():
            raise ValueError("missing owner")
        # Chat metadata timestamps can lag message edits. Reconcile all rows
        # each pass. Only changed JSONL reaches disk or the network.
        chats = db.execute("""
            SELECT id, user_id, title, current_message_id FROM chat
            WHERE user_id = ? AND id NOT LIKE 'local-%'
              AND NOT coalesce(json_extract(chat, '$.temporary'), 0)
              AND NOT coalesce(json_extract(meta, '$.temporary'), 0)
        """, (owner,))
        for chat in chats:
            counts["chats"] += 1
            rows = db.execute("""
                SELECT id, parent_id, role, content, output, model_id, created_at
                FROM chat_message WHERE chat_id = ? AND user_id = ?
            """, (chat["id"], owner))
            try:
                session, data = transcript(chat, rows)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                counts["errors"] += 1
                continue
            if not data:
                counts["empty"] += 1
                continue
            counts["exported"] += 1
            if root and replace(project / (session + ".jsonl"), data):
                counts["changed"] += 1
    return counts


def upload(root, destination):
    ssh = ("ssh -F /dev/null -i /home/bruth/.ssh/agentsview_upload -o IdentitiesOnly=yes "
           "-o UserKnownHostsFile=/home/bruth/.ssh/agentsview_known_hosts -o BatchMode=yes "
           "-o StrictHostKeyChecking=yes -o ConnectTimeout=15 -o ServerAliveInterval=30")
    # Exact existing upload-guard target. Normal rsync handles edited or
    # shortened conversations. Only files in the dedicated project can travel.
    subprocess.run([
        "/usr/bin/rsync", "-rt", "--timeout=300", "--chmod=Du=rwx,Dgo=,Fu=rw,Fgo=",
        "--include=/" + PROJECT + "/", "--include=/" + PROJECT + "/*.jsonl", "--exclude=*",
        "-e", ssh, str(root) + "/", destination + ":claude/projects/",
    ], check=True, timeout=420)


def notify(message):
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "watchdog.env"
    config = {}
    for line in credentials.read_text().splitlines():
        key, _, value = line.partition("=")
        if key in ("PUSHOVER_TOKEN", "PUSHOVER_USER"):
            config[key] = value.strip().strip("\"'")
    payload = urlencode(dict(token=config["PUSHOVER_TOKEN"], user=config["PUSHOVER_USER"],
                             title="AgentsView – Open WebUI", message=message)).encode()
    with urlopen("https://api.pushover.net/1/messages.json", payload, timeout=15) as response:
        if json.load(response)["status"] != 1:
            raise RuntimeError("Pushover rejected notification")


def health(path, ok):
    state = json.loads(path.read_text()) if path.exists() else {"failures": 0, "alerted": False}
    state["failures"] = 0 if ok else state["failures"] + 1
    try:
        if ok and state["alerted"]:
            notify("GTi transcript collection and NAS upload recovered.")
            state["alerted"] = False
        elif state["failures"] >= 3 and not state["alerted"]:
            notify("GTi transcript collection or NAS upload failed three times. Check agentsview-openwebui.service.")
            state["alerted"] = True
    finally:
        replace(path, json.dumps(state).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, type=uuid.UUID)
    parser.add_argument("--publish", metavar="USER@NAS", help="write and upload (default is read-only dry run)")
    args = parser.parse_args()
    os.umask(0o077)
    ok = False
    try:
        counts = collect(DATABASE, str(args.owner), STATE if args.publish else None)
        print(json.dumps(counts), flush=True)
        if args.publish and counts["exported"]:
            upload(STATE, args.publish)
        ok = counts["errors"] == 0 and counts["exported"] > 0
    except Exception as exc:
        # Never leak a conversation body, title or credential into the journal.
        print("collection/upload failed:", type(exc).__name__, file=sys.stderr)
    if args.publish:
        try:
            health(STATE / "health.json", ok)
        except Exception as exc:
            print("health reporting failed:", type(exc).__name__, file=sys.stderr)
            return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

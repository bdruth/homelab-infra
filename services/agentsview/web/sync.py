#!/usr/bin/python3
"""Sync Chrome-backed accounts locally. Only counts and fixed statuses leave here."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from contextlib import closing
import time
import urllib.error
import urllib.parse
import urllib.request

API = "http://127.0.0.1:8080/api/v1/"
DATABASE = Path("/data/sessions.db")
VECTORS = Path("/data/vectors.db")
OPENWEBUI = Path("/sources/beelink-gti/claude/projects/-open-webui")
TOKEN = Path("/etc/agentsview/token")
STATE = Path("/var/lib/agentsview-web")
DROP = Path("/var/lib/avcowork")
COWORK = Path("/data/.config/Claude/local-agent-mode-sessions")
ERRORS = {"browser_sync_auth_required": "sign in", "chrome_host_required": "browser offline",
          "chrome_host_update_required": "extension update required", "chrome_sync_running": "busy"}


def request(path, method, data=None):
    req = urllib.request.Request(API + path, method=method, data=data, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + TOKEN.read_text().strip(),
        "Accept": "text/event-stream" if path.endswith("=chrome") else "application/json"})
    return urllib.request.urlopen(req, timeout=300)


def setup():
    with request("import/claude-ai/chrome", "POST") as response:
        if response.status != 200:
            raise RuntimeError("Chrome host setup failed")


def consume(stream):
    event = ""
    for raw in stream:
        if raw.startswith(b"event:"):
            event = raw[6:].decode().strip()
        elif raw.startswith(b"data:") and event in ("done", "error"):
            obj = json.loads(raw[5:])
            if event == "error":
                return ERRORS.get(obj.get("code"), "sync failed")
            print(" ".join(f"{k}={int(obj[k])}" for k in ("imported", "updated", "skipped", "errors")))
            return "partial import" if obj["errors"] else "ok"
    return "interrupted"


def browser(provider):
    try:
        with request("import/" + provider + "/sync?browser=chrome", "POST") as stream:
            return consume(stream)
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            exc.close()
            return "archive busy"
        with exc:
            body = exc.read(16384).decode(errors="replace")
        return next((status for code, status in ERRORS.items() if code in body), "request failed")


def cowork():
    if (DROP / "sessions").is_dir():
        # No deletions or symlinks. Preserve the default Cowork discovery layout.
        subprocess.run(["/usr/bin/rsync", "-rt", "--chmod=D700,F600",
                        str(DROP / "sessions") + "/", str(COWORK) + "/"],
                       check=True, timeout=240, stderr=subprocess.DEVNULL)
    if not (DROP / "status.json").is_file():
        return "awaiting browser"
    with (DROP / "status.json").open() as f:
        obj = json.loads(f.read(4096))
    if time.time() - obj["updated_at"] > 5400:
        return "no current report"
    if obj["state"] == "incomplete" and obj.get("limited") and not obj.get("errors"):
        print("Cowork history may be limited to the most recent 100 sessions")
        return "ok"
    if obj["state"] == "running" and time.time() - obj["last_success"] < 5400:
        return "ok"
    return {"ok": "ok", "scope_required": "check personal workspace",
            "auth_required": "sign in", "running": "busy",
            "incomplete": "history incomplete", "rate_limited": "rate limited"}.get(obj["state"], "sync failed")


def missing_files(db, now):
    # Watchers can miss a batch arriving with a new directory. Respect trash.
    for root, pattern in ((OPENWEBUI, "*.jsonl"),
                          (COWORK, "cloud/personal/local_*/.claude/projects/cloud/*.jsonl")):
        if not root.is_dir():
            raise FileNotFoundError
        for path in root.glob(pattern):
            stat = path.stat()
            if stat.st_ctime > now - 900 or path.is_symlink():
                continue
            expected = stat.st_mtime_ns
            if root == COWORK:
                meta = path.parents[3].with_suffix(".json")
                expected = max(expected, meta.stat().st_mtime_ns)
            row = db.execute("SELECT file_size, file_mtime, deleted_at FROM sessions "
                             "WHERE file_path=? LIMIT 1", (str(path),)).fetchone()
            if row and (row[2] is not None or
                        (row[0] == stat.st_size and row[1] // 10**9 == expected // 10**9)):
                continue
            yield path


def check_index():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
        missing = list(missing_files(db, time.time()))
    if missing:
        print("transcripts awaiting indexing:", len(missing), flush=True)
    # Only request individual retries. A whole-archive pass pauses other writers.
    for path in missing[:20]:
        with request("sessions/sync", "POST", json.dumps({"path": str(path)}).encode()):
            pass
    return "index behind" if missing else "ok"


def start_backstop():
    with request("embeddings/status", "GET") as response:
        if json.load(response)["running"]:
            return False
    try:
        with request("embeddings/build", "POST", b'{"backstop":true}') as response:
            if response.status != 202:
                raise ValueError("unexpected build response")
            return True
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 409:  # A scheduled build won the race.
            return False
        raise


def check_semantic(now):
    # AgentsView 0.52 advances the vector mirror by conversation end time.
    # Historical imports can land behind that watermark. Give the normal
    # scheduler 15 minutes first. Require a searchable document stamped at
    # its current revision in the active generation.
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("ATTACH DATABASE ? AS vec", (VECTORS.as_uri() + "?mode=ro",))
        missing, = db.execute("""
            SELECT count(*) FROM sessions s
            WHERE (s.agent IN ('chatgpt', 'claude-ai', 'cowork') OR s.project = 'open_webui')
              AND s.deleted_at IS NULL AND s.is_automated = 0 AND s.user_message_count > 0
              AND unixepoch(s.created_at) <= ?
              AND NOT EXISTS (
                  SELECT 1 FROM vec.vector_messages doc
                  JOIN vec.message_vectors_stamps stamp
                    ON stamp.doc_key = doc.doc_key AND stamp.revision = doc.content_hash
                  JOIN vec.message_vectors_generations generation
                    ON generation.ordinal = stamp.ordinal AND generation.state = 'active'
                  JOIN vec.message_vectors_chunks chunk
                    ON chunk.ordinal = stamp.ordinal AND chunk.doc_key = doc.doc_key
                  WHERE doc.session_id = s.id
              )
        """, (now - 900,)).fetchone()

    # A backstop scans the entire archive. Coalesce late batches, avoid
    # overlapping a running build, and alert if the gap survives a scan.
    path = STATE / "semantic-gap.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    if not missing and not state.get("missing"):
        return "ok"
    first = state.get("first_seen", now) if state.get("missing") else now
    last = state.get("last_request")
    if missing:
        print("sessions awaiting semantic indexing:", missing, flush=True)
        if (last is None or now - last >= 6 * 3600) and start_backstop():
            last = now
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(missing=missing, first_seen=first, last_request=last)) + "\n")
    tmp.replace(path)
    return "semantic index behind" if missing and now - first >= 3600 else "ok"


def notify(message):
    creds = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "push").read_text())
    data = urllib.parse.urlencode(dict(**creds, title="AgentsView", message=message)).encode()
    with urllib.request.urlopen("https://api.pushover.net/1/messages.json", data, timeout=15) as r:
        if json.load(r)["status"] != 1:
            raise ValueError("alert delivery failed")


def record(provider, status, now):
    path = STATE / (provider + ".json")
    old = json.loads(path.read_text()) if path.exists() else {}
    good = status == "ok"
    alerted = old.get("alerted", False)
    failures = 0 if good else old.get("failures", 0) + 1
    last_ok = now if good else old.get("last_success", 0)
    # Allow first sign-in before notifying. Still alert if setup never completes.
    first = old.get("first_seen", now)
    send = (good and alerted) or (not alerted and failures >= 2 and
                                  (last_ok or now - first >= 7200))
    print(provider, status, flush=True)
    if send:
        try:
            location = "CT104" if provider in ("index", "semantic") else "VM 115"
            notify(provider + (": recovered" if good else f": {status} ({location})"))
            alerted = not good
        except (OSError, ValueError):
            print(provider, "alert failed", flush=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(first_seen=first, last_run=now, last_success=last_ok,
                                   failures=failures, alerted=alerted, status=status)) + "\n")
    tmp.replace(path)


def main():
    for provider in ("cowork", "index", "claude-ai", "chatgpt", "semantic"):
        try:
            if provider == "index":
                status = check_index()
            elif provider == "semantic":
                status = check_semantic(int(time.time()))
            elif provider == "cowork":
                status = cowork()
            else:
                status = browser(provider)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
            status = "collector error"
        record(provider, status, int(time.time()))


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--setup"]:
        setup()
    else:
        main()

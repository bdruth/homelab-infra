#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${TRIAGE_FIRST_PASS_WORKFLOW:?set the ID of the inactive serial first-pass workflow}"
schema=${TRIAGE_SCHEMA:-email_triage_rollout}
[[ "$schema" =~ ^[a-z][a-z0-9_]*$ && "$TRIAGE_FIRST_PASS_WORKFLOW" =~ ^[A-Za-z0-9_-]+$ ]] || exit 2
pilot_dir=${COLIBRI_PILOT_DIR:-/home/bruth/.local/share/colibri-pilot}
run_user=${COLIBRI_RUN_USER:-bruth}
prompt_server=${COLIBRI_PROMPT_SERVER:-/usr/local/libexec/colibri-email-prompt-server.py}
ollama_origin=${COLIBRI_OLLAMA_URL:-http://10.89.1.1:11434}
model=qwen3.6:35b-a3b-q4_K_M
colibri='colibri-email-triage.service'
adapter=email-triage-serial-qwen.service

exec 9>/run/lock/email-triage-serial-backfill.lock
flock -n 9 || exit 0

sql() {
  podman exec n8n-postgres psql -XAt -v ON_ERROR_STOP=1 -U n8n -d email_triage_shadow -c "$1"
}
qwen_unloaded() {
  curl -fsS --max-time 5 http://127.0.0.1:11434/api/ps | python3 -c '
import json,sys
models=json.load(sys.stdin)["models"]
sys.exit(any(m["name"].startswith("qwen3.6:35b") for m in models))
'
}
colibri_ready() {
  local result
  result=$(podman exec n8n node --input-type=module -e '
const reply=await fetch("http://127.0.0.1:18081/v1/models",{signal:AbortSignal.timeout(1500)})
  .catch(()=>null);
console.log(reply?.status ?? "");
') || return 1
  [[ "$result" == 401 || "$result" == 200 ]]
}

colibri_review_ready() {
  local container_pid service_pid
  container_pid=$(podman inspect n8n --format '{{.State.Pid}}') || return 1
  service_pid=$(systemctl show "$colibri" -p MainPID --value) || return 1
  [[ "$container_pid" =~ ^[1-9][0-9]+$ && "$service_pid" =~ ^[1-9][0-9]+$ ]] || return 1
  # The service already has the key. Read it in-process, never in arguments or logs.
  timeout 95 nsenter --target "$container_pid" --net -- python3 - "$service_pid" <<'PY'
import http.client
import json
from pathlib import Path
import sys

try:
    settings = Path(f"/proc/{int(sys.argv[1])}/environ").read_bytes().split(b"\0")
    key = next(item.split(b"=", 1)[1].decode() for item in settings
               if item.startswith(b"COLI_API_KEY="))
    messages = [
        {"role": "system", "content": "Classify this synthetic test. Reply only with "
                                     '{"category":"routine","evidence":null}.'},
        {"role": "user", "content": json.dumps({"current": "Your synthetic parcel was delivered."})},
    ]
    connection = http.client.HTTPConnection("127.0.0.1", 18082, timeout=90)
    try:
        connection.request("POST", "/review", json.dumps({"messages": messages}),
                           {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        with connection.getresponse() as response:
            result = json.loads(response.read(65536)) if response.status == 200 else {}
    finally:
        connection.close()
    windows = result["windows"]
    ready = result["complete"] is True and len(windows) == 1 and windows[0]["status"] == 200
except (OSError, ValueError, KeyError, TypeError, StopIteration, http.client.HTTPException):
    ready = False
sys.exit(not ready)
PY
}
wait_for() {
  local attempts=$1 attempt
  shift
  for ((attempt=1; attempt<=attempts; attempt++)); do
    if "$@"; then return 0; fi
    sleep 2
  done
  return 1
}
release_batch() {
  [[ "$(sql "SELECT $schema.end_first_pass_batch('$batch'::uuid)")" == t ]]
}
recover_colibri() {
  # Only call this with an owned database batch. Stop the private adapter before unloading Qwen.
  systemctl stop "$adapter" 2>/dev/null ||
    [[ "$(systemctl show "$adapter" -p LoadState --value)" == not-found ]] || return 1
  if ! qwen_unloaded; then
    curl -fsS --max-time 12 -o /dev/null -H 'Content-Type: application/json' \
      --data-binary '{"model":"qwen3.6:35b-a3b-q4_K_M","keep_alive":0}' \
      http://127.0.0.1:11434/api/generate || true
  fi
  wait_for 36 qwen_unloaded || return 1
  systemctl start "$colibri" || return 1
  wait_for 28 colibri_ready || return 1
  if ! colibri_review_ready; then
    echo 'Colibri failed its synthetic review after handoff. Restarting it before releasing the batch.'
    systemctl restart "$colibri" || return 1
    wait_for 28 colibri_ready || return 1
    colibri_review_ready || return 1
  fi
  # An interrupted n8n execution may still hold its short claim. Let the lease
  # expire before relinquishing the batch and giving Colibri the unfinished work.
  wait_for 125 release_batch || return 1
  batch=''
  echo 'Colibri completed a synthetic review and the first-pass batch is released.'
}
cleanup() {
  local status=$?
  trap - EXIT
  trap '' HUP INT TERM
  if [[ -n "$batch" ]] && ! recover_colibri; then
    echo 'Could not restore Colibri and release the batch. Re-run to recover before attempting another batch.' >&2
    exit 1
  fi
  exit "$status"
}

batch=$(sql "SELECT token FROM $schema.first_pass_batch")
[[ -z "$batch" || "$batch" =~ ^[[:xdigit:]-]{36}$ ]] || exit 2
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
if [[ -n "$batch" ]]; then
  echo 'Recovering an interrupted first-pass batch.'
  exit 0
fi
eligible_backfill() {
  sql "
SELECT count(*) FROM $schema.message
WHERE NOT is_live AND NOT colibri_required AND state='pending' AND available_at <= clock_timestamp()
AND EXISTS (SELECT 1 FROM $schema.checkpoint WHERE stream='backfill' AND cursor_value::jsonb->>'phase'='done')"
}
has_live_work() {
  local pending
  pending=$(sql "SELECT live_pending FROM $schema.health") || return 2
  [[ "$pending" =~ ^[0-9]+$ ]] || return 2
  ((pending > 0))
}
backlog=$(eligible_backfill)
[[ "$backlog" =~ ^[0-9]+$ ]] || exit 1
if ((backlog == 0)); then exit 0; fi
systemctl is-active --quiet "$colibri"
qwen_unloaded
batch=$(sql "SELECT $schema.begin_first_pass_batch()")
[[ -n "$batch" ]] || exit 0
if [[ ! "$batch" =~ ^[[:xdigit:]-]{36}$ ]]; then
  batch=''
  exit 2
fi

systemctl stop "$colibri"
[[ "$(systemctl show "$colibri" -p ActiveState --value)" == inactive ]]
pid=$(podman inspect n8n --format '{{.State.Pid}}')
[[ "$pid" =~ ^[1-9][0-9]+$ ]]
uid=$(id -u "$run_user")
((uid > 0))
systemd-run --unit="$adapter" --collect --property=RuntimeMaxSec=8min \
  --property=StandardOutput=null --property=StandardError=null \
  --property="EnvironmentFile=$pilot_dir/n8n-api.env" --setenv="COLIBRI_OLLAMA_URL=$ollama_origin" \
  --setenv="COLIBRI_OLLAMA_MODEL=$model" \
  /usr/bin/nsenter --target "$pid" --net /usr/bin/setpriv --reuid "$uid" \
  --regid "$(id -g "$run_user")" --init-groups --no-new-privs /usr/bin/python3 \
  "$prompt_server" "$pilot_dir/colibri-v2.2.0/c" "$pilot_dir/prompt-tools/count" \
  "$pilot_dir/models/qwen38-flash-next-iq3.colibri/tokenizer.json" 4096 --first-pass-only

adapter_ready() {
  [[ "$(podman exec n8n node --input-type=module -e '
const reply=await fetch("http://127.0.0.1:18083/first-pass",{
  method:"POST",body:"{}",signal:AbortSignal.timeout(1500)}).catch(()=>null);
console.log(reply?.status ?? "");
')" == 401 ]]
}
wait_for 22 adapter_ready
deadline=$((SECONDS + 360))
for ((item=0; item<12 && SECONDS + 180 <= deadline; item++)); do
  if has_live_work; then
    echo 'Live mail is waiting. Returning to Colibri.'
    break
  elif [[ $? == 2 ]]; then
    exit 1
  fi
  backlog=$(eligible_backfill)
  [[ "$backlog" =~ ^[0-9]+$ ]] || exit 1
  if ((backlog == 0)); then break; fi
  podman exec -e N8N_RUNNERS_BROKER_PORT=5683 -e N8N_DIAGNOSTICS_ENABLED=false -e N8N_LOG_LEVEL=error \
    n8n timeout -k 8 175 n8n execute --id="$TRIAGE_FIRST_PASS_WORKFLOW" >/dev/null 2>&1 || {
      echo 'The serial first-pass execution failed. Returning to Colibri.' >&2
      exit 1
    }
done

recover_colibri
# Leave the lease free for the minute-scheduled worker before another Qwen batch.
sleep 60

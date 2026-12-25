#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [[ ${TRIAGE_TEST_ROOTFUL:-0} == 1 ]]; then
  # sudo starts the external Podman executable, bypassing this shell function.
  # shellcheck disable=SC2032,SC2033
  podman() { sudo -n podman "$@"; }
fi

n8n_image=docker.io/n8nio/n8n:3.7.6@sha256:159f0a34add1ebc16dfc788997f2c2d7efafc505527ce735564245520df7d7b4
pg_image=docker.io/library/postgres:16
workdir=$(mktemp -d)
network="email-triage-test-$$"
postgres="$network-db"
mock="$network-mock"
scheduler="$network-scheduler"
cleanup() {
  podman rm -f "$scheduler" >/dev/null 2>&1 || true
  podman stop "$mock" >/dev/null 2>&1 || true
  podman rm -f -v "$postgres" >/dev/null 2>&1 || true
  podman network rm "$network" >/dev/null 2>&1 || true
  rm -rf "$workdir"
}
trap cleanup EXIT

mkdir "$workdir/n8n"
chmod 755 "$workdir"
cp -f shadow-mock.cjs "$workdir/"
password=$(openssl rand -hex 24)
printf 'POSTGRES_PASSWORD=%s\n' "$password" > "$workdir/postgres.env"
printf 'N8N_ENCRYPTION_KEY=%s\n' "$(openssl rand -hex 32)" > "$workdir/n8n.env"
printf 'N8N_RUNNERS_TASK_TIMEOUT=300\n' >> "$workdir/n8n.env"
printf '[{"id":"ledger","name":"Email triage ledger","type":"postgres","data":{"host":"postgres","database":"ledger","user":"postgres","password":"%s","port":5432,"ssl":"disable"}}]\n' "$password" > "$workdir/credentials.json"

generate() {
  if command -v node >/dev/null; then node "$@"
  else podman run --rm --pull=never --network none --entrypoint node -v "$PWD:/source:ro" \
    --workdir /source "$n8n_image" "$@"
  fi
}
generate build-intake.mjs live gmail ledger > "$workdir/live.json"
generate build-intake.mjs backfill gmail ledger > "$workdir/backfill.json"
if [[ -n ${TRIAGE_TEST_WORKER_JSON:-} ]]; then
  cp -f "$TRIAGE_TEST_WORKER_JSON" "$workdir/worker.json"
else
  generate build-shadow-worker.mjs gmail ledger colibri > "$workdir/worker.json"
fi
first_pass=$(python3 -c 'import json,sys; print(int(any(n["id"]=="first-pass" for n in json.load(open(sys.argv[1]))["nodes"])))' "$workdir/worker.json")
generate build-review-view.mjs ledger > "$workdir/view.json"
if [[ -n ${TRIAGE_TEST_LABEL_JSON:-} ]]; then
  cp -f "$TRIAGE_TEST_LABEL_JSON" "$workdir/labels.json"
fi
if [[ -n ${TRIAGE_TEST_SERIAL_JSON:-} ]]; then
  cp -f "$TRIAGE_TEST_SERIAL_JSON" "$workdir/serial.json"
fi

python3 - "$workdir" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
workflows = []
for name in ('live', 'backfill', 'worker', 'view', 'labels', 'serial'):
    path = root / (name + '.json')
    if not path.exists():
        continue
    workflow = json.loads(path.read_text())
    workflow['id'] = 'triage-' + name
    workflow['active'] = False
    for node in workflow['nodes']:
        if node['type'] == 'n8n-nodes-base.httpRequest':
            params = node['parameters']
            params.pop('authentication', None)
            params.pop('genericAuthType', None)
            node.pop('credentials', None)
            params['url'] = (params['url'].replace('https://gmail.googleapis.com', 'http://mock:8080')
                .replace('http://127.0.0.1:18081', 'http://mock:8080')
                .replace('http://127.0.0.1:18083', 'http://mock:8080')
                .replace('http://127.0.0.1:18082', 'http://mock:8080'))
        if node['type'] == 'n8n-nodes-base.code':
            params = node['parameters']
            params['jsCode'] = params['jsCode'].replace('https://gmail.googleapis.com', 'http://mock:8080')
        if name in ('live', 'worker') and node['type'] == 'n8n-nodes-base.scheduleTrigger':
            node['parameters']['rule']['interval'] = [{'field': 'seconds', 'secondsInterval': 3}]
    workflows.append(workflow)
(root / 'workflows.json').write_text(json.dumps(workflows))
PY

podman network create --internal "$network" >/dev/null
podman run -d --pull=never --network "$network" --network-alias postgres --name "$postgres" \
  --env-file "$workdir/postgres.env" -e POSTGRES_DB=ledger "$pg_image" >/dev/null
podman run -d --rm --pull=never --network "$network" --network-alias mock --name "$mock" \
  --entrypoint node -v "$workdir/shadow-mock.cjs:/tmp/shadow-mock.cjs:ro" "$n8n_image" /tmp/shadow-mock.cjs >/dev/null
wait_for_postgres() {
  local attempt
  for attempt in $(seq 1 30); do
    if podman exec "$postgres" pg_isready -h 127.0.0.1 -U postgres -d ledger >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo 'Test Postgres did not start'
  return 1
}
wait_for_postgres
podman exec -i "$postgres" psql -Xq -v ON_ERROR_STOP=1 -U postgres -d ledger < ledger.sql
podman exec -i "$postgres" psql -Xq -v ON_ERROR_STOP=1 -U postgres -d ledger < ledger.test.sql
if [[ -n ${TRIAGE_TEST_LABEL_JSON:-} ]]; then
  podman exec -i "$postgres" psql -Xq -v ON_ERROR_STOP=1 -U postgres -d ledger < label-ledger.sql
  podman exec -i "$postgres" psql -Xq -v ON_ERROR_STOP=1 -U postgres -d ledger < label-ledger.test.sql
fi

# The internal fixture network contains only the synthetic integrations.
cli() {
  podman run --rm --pull=never --network "$network" --env-file "$workdir/n8n.env" \
    -e N8N_DIAGNOSTICS_ENABLED=false -e N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    -e "N8N_LOG_LEVEL=${TRIAGE_N8N_LOG_LEVEL:-error}" \
    -v "$workdir/credentials.json:/tmp/credentials.json:ro" \
    -v "$workdir/workflows.json:/tmp/workflows.json:ro" \
    -v "$workdir/n8n:/home/node/.n8n" "$n8n_image" "$@"
}
run_flow() {
  local id=$1
  local output=$2
  if ! cli execute --id="$id" --rawOutput > "$workdir/$output" 2>&1; then
    printf 'Execution %s failed at %s\n' "$id" "$output"
    tail -c 1800 "$workdir/$output"
    return 1
  fi
}
query() {
  podman exec "$postgres" psql -XAt -v ON_ERROR_STOP=1 -U postgres -d ledger -c "$1"
}
assert_query() {
  actual=$(query "$1")
  if test "$actual" != "$2"; then
    printf 'Ledger assertion failed for %s\nExpected: %s\nActual: %s\n' "$1" "$2" "$actual"
    exit 1
  fi
}
restart_postgres() {
  local previous_start
  previous_start=$(query "SELECT pg_postmaster_start_time()")
  podman restart "$postgres" >/dev/null
  wait_for_postgres
  assert_query "SELECT pg_postmaster_start_time() > '$previous_start'::timestamptz" t
}
start_scheduler() {
  podman run -d --pull=never --network "$network" --name "$scheduler" --env-file "$workdir/n8n.env" \
    -e N8N_DIAGNOSTICS_ENABLED=false -e N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    -v "$workdir/n8n:/home/node/.n8n" "$n8n_image" start >/dev/null
  local attempt
  for ((attempt = 1; attempt <= 45; attempt++)); do
    if podman exec "$scheduler" node -e 'fetch("http://127.0.0.1:5678/healthz/readiness")
      .then(response => { if (!response.ok) process.exitCode = 1; })
      .catch(() => { process.exitCode = 1; })' >/dev/null 2>&1; then
      return
    fi
    sleep 1
  done
  podman logs --tail 45 "$scheduler" >&2
  return 1
}
# n8n 3 creates the credential encryption key during its first server startup.
start_scheduler
podman stop "$scheduler" >/dev/null
podman rm "$scheduler" >/dev/null
cli import:credentials --input=/tmp/credentials.json
cli import:workflow --input=/tmp/workflows.json
run_flow triage-live profile.json
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 200
run_flow triage-backfill recent.json
assert_query "SELECT cursor_value::jsonb ->> 'phase' FROM email_triage.checkpoint WHERE stream='backfill'" snapshot
restart_postgres
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 200
assert_query "SELECT cursor_value::jsonb ->> 'phase' FROM email_triage.checkpoint WHERE stream='backfill'" snapshot
run_flow triage-backfill older.json
assert_query "SELECT backfill_captured || ':' || backfill_accounted || ':' || backfill_capture_phase FROM email_triage.health" 3:1:done
if cli execute --id=triage-live --rawOutput > "$workdir/failure.json"; then
  echo 'Expected metadata fetch failure did not stop the batch'; exit 1
fi
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 200
run_flow triage-live live.json
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 203
assert_query "SELECT count(*) FROM email_triage.message" 4
run_flow triage-worker first-review.json
assert_query "SELECT state || ':' || attempt_count FROM email_triage.message WHERE message_id='urgent'" pending:1
restart_postgres
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 203
assert_query "SELECT state || ':' || attempt_count FROM email_triage.message WHERE message_id='urgent'" pending:1
query "UPDATE email_triage.message SET available_at=clock_timestamp() WHERE message_id='urgent'" >/dev/null
run_flow triage-worker first-review-retry.json
assert_query "SELECT count(*) FROM email_triage.message WHERE state='finished' AND is_live" 1
run_flow triage-worker second-review.json
run_flow triage-worker third-review.json
run_flow triage-worker fourth-review.json
assert_query "SELECT thread_id || ':' || category FROM email_triage.needs_attention" thread-live:payment_exception
assert_query "SELECT category || ':' || review_reason FROM email_triage.message WHERE message_id='older'" routine:older_payment_resolved_in_thread
manual='thread-attachment:missing_plain_text'
failures='thread-attachment'
if [[ "$first_pass" == 0 ]]; then
  manual+=$'\nthread-recent:incomplete_window_coverage'
  failures+=$'\nthread-recent'
else
  assert_query "SELECT category FROM email_triage.message WHERE message_id='recent'" routine
fi
assert_query "SELECT thread_id || ':' || review_reason FROM email_triage.manual_review ORDER BY thread_id" "$manual"
assert_query "SELECT count(*) FROM email_triage.alert" 0
assert_query "SELECT thread_id FROM email_triage.processing_failures ORDER BY thread_id" "$failures"
assert_query "SELECT count(*) FROM email_triage.shadow_alert_candidates" 1
assert_query "SELECT live_pending || ':' || backfill_pending FROM email_triage.health" 0:0
assert_query "SELECT backfill_accounted FROM email_triage.health" 3
TRIAGE_N8N_LOG_LEVEL=info run_flow triage-view review-view.json
if ! grep -q 'https://mail.google.com/mail/#all/thread-live' "$workdir/review-view.json"; then
  echo 'Expected Gmail link missing from the shadow review view'
  tail -c 2200 "$workdir/review-view.json"
  exit 1
fi
if grep -q 'insufficient funds' "$workdir/review-view.json"; then
  echo 'Raw mail leaked into the review view'; exit 1
fi
run_flow triage-live expired.json
assert_query "SELECT cursor_value::jsonb->>'recoverProfile' FROM email_triage.checkpoint WHERE stream='live'" true
run_flow triage-live fresh-profile.json
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 250
run_flow triage-live recovery-page.json
assert_query "SELECT is_live FROM email_triage.message WHERE message_id='recovered'" t
assert_query "SELECT count(*) FROM email_triage.message WHERE message_id='urgent' AND is_live" 1
assert_query "SELECT arrival_history_id FROM email_triage.message WHERE message_id='urgent'" 202
assert_query "SELECT arrival_history_id IS NULL FROM email_triage.message WHERE message_id='recovered'" t
run_flow triage-live resumed-history.json
assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" 251
run_flow triage-worker recovery-review.json
assert_query "SELECT state || ':' || attempt_count FROM email_triage.message WHERE message_id='recovered'" pending:1
query "UPDATE email_triage.message SET available_at=clock_timestamp() WHERE message_id='recovered'" >/dev/null
run_flow triage-worker recovery-review-retry.json
assert_query "SELECT category FROM email_triage.message WHERE message_id='recovered'" payment_exception
assert_query "SELECT count(*) FROM email_triage.shadow_alert_candidates" 2
if [[ -n ${TRIAGE_TEST_LABEL_JSON:-} ]]; then
  run_flow triage-labels first-label-sync.json
  assert_query "SELECT count(*) FROM email_triage.thread_queue WHERE label_review_id = message_id" 2
  query "UPDATE email_triage.thread_queue SET label_sync_after=clock_timestamp()" >/dev/null
  run_flow triage-labels repeated-label-sync.json
  test "$(podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/label-writes").then(r=>r.json()).then(r=>console.log(r.labelWrites))')" = 2
  podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/dismiss-live").then(r=>{if(!r.ok)process.exitCode=1})'
  query "UPDATE email_triage.thread_queue SET label_sync_after=clock_timestamp()" >/dev/null
  run_flow triage-labels label-removed.json
  assert_query "SELECT active FROM email_triage.thread_queue WHERE thread_id='thread-live'" f
  assert_query "SELECT active FROM email_triage.thread_queue WHERE thread_id='thread-recovered'" t
  arrival=$(podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/new-reply-after-expiry").then(r=>r.json()).then(r=>console.log(r.arrivalHistoryId))')
  [[ "$arrival" =~ ^[0-9]+$ ]]
  query "INSERT INTO email_triage.message(message_id, thread_id, received_at, is_live, state, category, reviewed_at, arrival_history_id)
    VALUES ('new-reply','thread-live',clock_timestamp(),true,'finished','personal_reply',clock_timestamp(),$arrival)" >/dev/null
  assert_query "SELECT email_triage.admit_message('new-reply')" t
  query "UPDATE email_triage.thread_queue SET label_sync_after=clock_timestamp()" >/dev/null
  run_flow triage-labels label-reopened.json
  assert_query "SELECT message_id || ':' || label_review_id || ':' || active FROM email_triage.thread_queue WHERE thread_id='thread-live'" new-reply:new-reply:true
  podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/dismiss-live").then(r=>{if(!r.ok)process.exitCode=1})'
  query "UPDATE email_triage.thread_queue SET label_sync_after=clock_timestamp()" >/dev/null
  run_flow triage-labels label-removed-again.json
  assert_query "SELECT active FROM email_triage.thread_queue WHERE thread_id='thread-live'" f
  test "$(podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/label-writes").then(r=>r.json()).then(r=>console.log(r.labelWrites))')" = 3
fi

if [[ -n ${TRIAGE_TEST_SERIAL_JSON:-} ]]; then
  query "INSERT INTO email_triage.message(message_id,thread_id,received_at,is_live) VALUES
    ('serial-delivery','thread-serial-delivery',clock_timestamp() - interval '1 second',false),
    ('serial-returned','thread-serial-returned',clock_timestamp() - interval '2 seconds',false)" >/dev/null
  run_flow triage-serial serial-closed.json
  assert_query "SELECT count(*) FROM email_triage.message WHERE message_id LIKE 'serial-%' AND attempt_count=0" 2
  batch=$(query "SELECT email_triage.begin_first_pass_batch()")
  [[ -n "$batch" ]]
  run_flow triage-worker colibri-hold.json
  assert_query "SELECT count(*) FROM email_triage.message WHERE message_id LIKE 'serial-%' AND attempt_count=0" 2
  run_flow triage-serial serial-quiet.json
  assert_query "SELECT category || ':' || review_reason FROM email_triage.message WHERE message_id='serial-delivery'" routine:first_pass_routine
  run_flow triage-serial serial-risky.json
  assert_query "SELECT state || ':' || attempt_count || ':' || colibri_required FROM email_triage.message WHERE message_id='serial-returned'" pending:0:true
  run_flow triage-serial serial-no-repeat.json
  assert_query "SELECT state || ':' || attempt_count FROM email_triage.message WHERE message_id='serial-returned'" pending:0
  assert_query "SELECT email_triage.end_first_pass_batch('$batch'::uuid)" t
  run_flow triage-worker serial-colibri.json
  assert_query "SELECT category FROM email_triage.message WHERE message_id='serial-returned'" payment_exception
fi

# The CLI tests above exercise individual workflows. Publish and run the daemon on this
# isolated network too, with only the live intake and review worker active.
cli publish:workflow --id=triage-live
cli publish:workflow --id=triage-worker
start_scheduler
check_scheduled_arrival() {
  local id=$1 history=$2 attempt
  podman exec "$mock" node -e 'fetch("http://127.0.0.1:8080/fixture/scheduled-arrival")
    .then(r=>r.json()).then(r=>{if(r.id!==process.argv[1])process.exitCode=1})' "$id"
  for ((attempt = 1; attempt <= 45; attempt++)); do
    if [[ "$(query "SELECT category FROM email_triage.message WHERE message_id='$id' AND is_live")" == routine ]]; then
      assert_query "SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint WHERE stream='live'" "$history"
      assert_query "SELECT count(*) FROM email_triage.message WHERE message_id='$id'" 1
      assert_query "SELECT arrival_history_id FROM email_triage.message WHERE message_id='$id'" "$history"
      return
    fi
    sleep 1
  done
  podman logs --tail 45 "$scheduler" >&2
  echo "Scheduled intake did not review $id" >&2
  return 1
}
check_scheduled_arrival scheduled-1 252
podman restart "$scheduler" >/dev/null
check_scheduled_arrival scheduled-2 253
assert_query "SELECT count(*) FROM email_triage.alert" 0
echo 'Read-only n8n intake and worker passed against an isolated synthetic mailbox, including scheduled reviews across daemon restart.'

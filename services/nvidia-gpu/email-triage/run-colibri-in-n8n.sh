#!/usr/bin/env bash
set -euo pipefail

: "${COLIBRI_PILOT_DIR:?set COLIBRI_PILOT_DIR}"
: "${COLIBRI_RUN_USER:?set COLIBRI_RUN_USER}"
: "${COLI_API_KEY:?configure COLI_API_KEY via a protected environment file}"
: "${COLIBRI_CONTEXT_TOKENS:?set the measured context size}"

case "$COLIBRI_CONTEXT_TOKENS" in
    2048|4096|8192) ;;
    *) echo "Unsupported Colibri context" >&2; exit 1 ;;
esac

container_pid() {
    /usr/bin/podman inspect n8n --format '{{.State.Pid}}'
}

pid=$(container_pid)
if [[ ! "$pid" =~ ^[1-9][0-9]+$ ]]; then
    echo "n8n container has no running PID" >&2
    exit 1
fi
home=$(getent passwd "$COLIBRI_RUN_USER" | cut -d: -f6)
uid=$(id -u "$COLIBRI_RUN_USER")
gid=$(id -g "$COLIBRI_RUN_USER")
if [[ "$uid" == 0 || -z "$home" ]]; then
    echo "Colibri must run as an existing unprivileged user" >&2
    exit 1
fi

cd "$COLIBRI_PILOT_DIR/colibri-v2.2.0/c"
export CUDA_DEVICE_ORDER=PCI_BUS_ID OMP_NUM_THREADS=8 OMP_WAIT_POLICY=PASSIVE
export COLI_PREFIX_STORE=0 COLI_PARK=0 Q38_PREFIX_DISK=0
model="$COLIBRI_PILOT_DIR/models/qwen38-flash-next-iq3.colibri"
counter="${COLIBRI_PROMPT_COUNTER:-$COLIBRI_PILOT_DIR/prompt-tools/count}"
counter_server="${COLIBRI_PROMPT_SERVER:-/usr/local/libexec/colibri-email-prompt-server.py}"

in_namespace() {
    exec /usr/bin/nsenter --target "$pid" --net -- \
        /usr/bin/setpriv --reuid "$uid" --regid "$gid" --init-groups --no-new-privs \
        /usr/bin/env HOME="$home" "$@"
}

# The children process raw mail. Keep lifecycle messages in the parent journal.
in_namespace /usr/bin/python3 "$counter_server" "$PWD" "$counter" "$model/tokenizer.json" "$COLIBRI_CONTEXT_TOKENS" >/dev/null 2>&1 &
token_server=$!
in_namespace /usr/bin/python3 "$PWD/coli" serve \
    --model "$model" \
    --model-id qwen38-iq3-pilot --gpu 1 --vram 4.5 --ram 15 --ctx "$COLIBRI_CONTEXT_TOKENS" --no-think --no-tune-profile \
    --host 127.0.0.1 --port 18081 --kv-slots 1 --max-queue 1 --queue-timeout 30 >/dev/null 2>&1 &
server=$!
trap 'kill "$server" "$token_server" 2>/dev/null || true; wait "$server" "$token_server" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM

while kill -0 "$server" 2>/dev/null && kill -0 "$token_server" 2>/dev/null; do
    if [[ "$(container_pid)" != "$pid" ]]; then
        echo "n8n was replaced, reconnecting Colibri to the new namespace" >&2
        exit 1
    fi
    sleep 5
done
echo "Colibri or its prompt counter exited" >&2
exit 1

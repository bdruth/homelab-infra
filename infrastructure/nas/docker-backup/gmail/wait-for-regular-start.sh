#!/bin/sh
set -eu

entrypoint=/entrypoint.sh
if [ "$#" -gt 0 ]; then
    exec "$entrypoint" "$@"
fi

target=${GYB_FIRST_START_EPOCH:?Set the next regular backup timestamp}
case "$target" in
    *[!0-9]*|0*)
        printf 'Invalid first backup timestamp\n' >&2
        exit 1
        ;;
esac
if [ "${#target}" -ne 10 ] || [ "$(date -d "@$target" +%T)" != 02:00:00 ]; then
    printf 'The first backup timestamp must be the regular local 02:00 slot\n' >&2
    exit 1
fi

now=$(date +%s)
if [ "$((target - now))" -gt 93600 ]; then
    printf 'The first backup timestamp is beyond the next regular slot\n' >&2
    exit 1
fi

waiter=''
stop() {
    if [ -n "$waiter" ]; then
        kill "$waiter" 2>/dev/null || :
    fi
    exit 143
}
trap stop HUP INT TERM
while [ "$now" -lt "$target" ]; do
    remaining=$((target - now))
    if [ "$remaining" -gt 60 ]; then remaining=60; fi
    sleep "$remaining" &
    waiter=$!
    wait "$waiter"
    waiter=''
    now=$(date +%s)
done
trap - HUP INT TERM
exec "$entrypoint"

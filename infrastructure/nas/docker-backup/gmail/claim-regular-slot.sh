#!/bin/sh
set -eu

export TZ=America/Chicago
[ "$#" -eq 2 ] || exit 2
when=$1
state=$2
case "$when" in ''|*[!0-9]*|0*) exit 2 ;; esac
[ -d "$state" ] && [ ! -L "$state" ] || exit 1

day=$(date -d "@$when" +%F)
while :; do
    if slot=$(date -d "$day 02:00:00" +%s 2>/dev/null) &&
       [ "$(date -d "@$slot" +'%F %T')" = "$day 02:00:00" ] &&
       [ "$when" -lt "$((slot + 120))" ]; then
        marker=$state/$day
        if [ -L "$marker" ]; then exit 1; fi
        if [ ! -d "$marker" ]; then
            if [ "$when" -lt "$slot" ]; then
                printf 'wait %s\n' "$slot"
                exit 0
            fi
            if mkdir -m 700 "$marker" 2>/dev/null; then
                # Flush the reservation before releasing the backup process.
                # Never remove it after a failed or interrupted backup.
                if ! sync "$marker" "$state"; then
                    printf '%s\n' 'Could not persist the Gmail backup slot' >&2
                    exit 1
                fi
                printf 'claimed %s\n' "$slot"
                exit 0
            fi
            [ -d "$marker" ] && [ ! -L "$marker" ] || exit 1
        fi
    fi
    day=$(date -d "$day 12:00:00 tomorrow" +%F)
done

#!/bin/sh
# This archive has one Docker writer. 0.46.1 can mistake the previous
# container's persisted PID 1 record for a live daemon after an abrupt exit.
set -eu

if [ "$$" -ne 1 ] || [ "${AGENTSVIEW_DATA_DIR:-/data}" != /data ]; then
    echo "agentsview-entrypoint: only valid as container PID 1 with /data" >&2
    exit 1
fi

# Keep this lock across exec; a second managed container must not move the
# active server's record. Never remove this lock file or the SQLite locks.
exec 9>/data/container-owner.lock
if ! flock -n 9; then
    echo "agentsview-entrypoint: another container owns this archive" >&2
    exit 1
fi

if [ -e /data/daemon.1.json ]; then
    mv -f /data/daemon.1.json /data/daemon.1.json.previous
    echo "agentsview-entrypoint: preserved stale PID 1 record before startup" >&2
fi

exec /usr/local/bin/agentsview "$@"

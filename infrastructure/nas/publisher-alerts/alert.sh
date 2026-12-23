#!/bin/sh
set -eu
umask 077

unit=${1:-}
case "$unit" in
    homelab-channels-native-backup.service) backup='Channels DVR' ;;
    homelab-excalidraw-redis-backup.service) backup='Excalidraw Redis' ;;
    *) printf 'Unknown NAS backup publisher\n' >&2; exit 2 ;;
esac

log_dir=/volume1/@homelab-publisher-failures
if [ ! -L "$log_dir" ] && install -d -o root -g root -m 0700 "$log_dir" &&
    report=$(mktemp "$log_dir/$unit.XXXXXXXX") &&
    {
        date -u '+%Y-%m-%dT%H:%M:%SZ'
        systemctl show "$unit" -p Result -p ExecMainCode -p ExecMainStatus -p ExecMainExitTimestamp || :
        journalctl -b -u "$unit" -n 60 --no-pager -o short-iso || :
    } >>"$report" 2>&1 && [ -s "$report" ]; then
    detail="Diagnostics were saved on Synology1 at $report."
else
    detail='Unable to save diagnostics. Check the service journal on Synology1.'
    printf '%s\n' "$detail" >&2
fi

/usr/syno/bin/synodsmnotify @administrators "NAS $backup backup failed" \
    "The scheduled $backup backup publisher failed. $detail"

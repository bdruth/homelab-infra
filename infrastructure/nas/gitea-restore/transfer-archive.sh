#!/bin/bash
set -euo pipefail
umask 077
export LC_ALL=C

if [[ $# != 4 || ! "$3" =~ ^[1-9][0-9]{0,7}$ || ! "$4" =~ ^[1-9][0-9]{8,9}$ ]]; then
    echo 'Usage: transfer-archive.sh STAGE COMPONENT ARCHIVE_VERSION DEADLINE_EPOCH' >&2
    exit 64
fi
deadline=$4
remaining=$((deadline - $(date +%s)))
if (( remaining <= 0 )); then
    echo 'Gitea archive transfer deadline has elapsed.' >&2
    exit 75
fi

# Include SSH admission and publication in the deadline, not only the stream.
exec timeout --kill-after=10 "${remaining}s" /bin/bash -s -- "$@" <<'TRANSFER'
set -euo pipefail
stage=$1
component=$2
archive=$3
deadline=$4
synology=$(cat "$stage/dsm-destination.private.txt")
target=$(cat "$stage/gti-stage")
case "$synology" in
  */../*|*/./*|*//*|*$'\n'*) exit 2 ;;
esac
[[ "$synology" =~ ^(/volume1|/var/services)/homes/[a-zA-Z0-9_.-]+/homelab-gitea-full-$archive\.[a-zA-Z0-9]{8}$ ]]
[[ "$target" =~ ^/var/tmp/homelab-gitea-archive-rehearsal\.[a-zA-Z0-9]{8}$ ]]
case "$component" in
  database) parent=database; folder=docker ;;
  app) parent=app; folder=gitea ;;
  *) exit 2 ;;
esac
python3 -c '
import json, sys
with open(sys.argv[1]) as source:
    receipt = json.load(source)
if not (receipt["component"] == sys.argv[2]
        and receipt["archive_version"] == int(sys.argv[3])
        and receipt["completed"] is True):
    sys.exit("The completed archive copy receipt does not match the transfer.")
' "$stage/$component-copy-terminal.json" "$component" "$archive"
opts=(-T -o BatchMode=yes -o IdentityAgent=none -o StrictHostKeyChecking=yes -o ConnectTimeout=7 -o ServerAliveInterval=10 -o ServerAliveCountMax=2)
recorded_path=$synology
synology=$(ssh "${opts[@]}" synology1 "realpath -- '$recorded_path'" </dev/null)
[[ "$synology" =~ ^/volume1/homes/[a-zA-Z0-9_.-]+/homelab-gitea-full-$archive\.[a-zA-Z0-9]{8}$ ]]
expected_path="/volume1/homes/${recorded_path#*/homes/}"
test "$synology" = "$expected_path"

# A timed-out or failed stream leaves only the private partial directory.
receiving="$target/inputs/$component.partial"
published="$target/inputs/$component"
ssh "${opts[@]}" beelink-gti "test \"\$(date +%s)\" -lt '$deadline' && sudo -n test ! -e '$published' && sudo -n mkdir -m 700 '$receiving'" </dev/null
# SSH client exit does not guarantee that a quiet or blocked peer has stopped.
# Each peer starts its own countdown from the same absolute deadline.
peer_remaining="remaining=\$(( $deadline - \$(date +%s) )); test \"\$remaining\" -gt 0"
peer_timeout='/usr/bin/timeout --kill-after=10 "${remaining}s"'
source_tree='cd "$1" && test -d "$2" && test ! -L "$2" && exec tar --sparse --one-file-system --numeric-owner -cf - "$2"'
ssh "${opts[@]}" synology1 "$peer_remaining && exec $peer_timeout /bin/sh -c '$source_tree' archive-source '$synology/$parent' '$folder'" </dev/null |
  pv -L 16m -f -b -r 2>"$stage/$component-rate.log" |
  ssh "${opts[@]}" beelink-gti "$peer_remaining && exec sudo -n $peer_timeout tar --no-same-owner --no-same-permissions -xf - -C '$receiving'"
ssh "${opts[@]}" beelink-gti "test \"\$(date +%s)\" -lt '$deadline' && sudo -n test -d '$receiving/$folder' && sudo -n test ! -L '$receiving/$folder' && sudo -n mv -T '$receiving' '$published'" </dev/null
TRANSFER

#!/bin/sh
set -eu
# The working directory is private and also holds the key. Never sync '.'.
set -- sessions
for file in status.json organization; do
  if [ -f "$file" ] && [ ! -L "$file" ]; then
    set -- "$@" "$file"
  fi
done
[ -d sessions ] && [ ! -L sessions ] || exit 1

export RSYNC_RSH='ssh -F /dev/null -i /var/lib/agentsview-cowork/id_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/opt/agentsview-cowork/known_hosts'
exec rsync -rtp --chmod=D750,F640 --timeout=120 --no-links \
  --include='*/' --include='/organization' --include='/status.json' \
  --include='local_*.json' --include='*.jsonl' --exclude='*' \
  "$@" avcowork@192.168.7.58:.

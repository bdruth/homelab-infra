#!/bin/bash
set -euo pipefail
script=infrastructure/nas/gitea-restore/transfer-archive.sh
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
mkdir "$fixture/bin"
export GITEA_FIXTURE_LOG="$fixture/ssh-calls"
export GITEA_FIXTURE_RESOLVED=/volume1/homes/test/homelab-gitea-full-1441.A1b2C3d4
cat > "$fixture/bin/ssh" <<'FAKE_SSH'
#!/bin/bash
set -euo pipefail
last=${!#}
case "$last" in
    realpath*) echo resolve >> "$GITEA_FIXTURE_LOG"; printf '%s\n' "$GITEA_FIXTURE_RESOLVED" ;;
    *mkdir*) echo receive >> "$GITEA_FIXTURE_LOG" ;;
    *'tar --sparse'*)
        [[ "$last" == *'exec /usr/bin/timeout --kill-after=10 "${remaining}s" /bin/sh'* ]]
        [[ "$last" == *'test "$remaining" -gt 0'* ]]
        echo stream >> "$GITEA_FIXTURE_LOG"
        if [[ "${GITEA_FIXTURE_STALL:-0}" == 1 ]]; then sleep 60; fi
        printf 'fixture\n'
        ;;
    *'tar --no-same-owner'*)
        [[ "$last" == *'exec sudo -n /usr/bin/timeout --kill-after=10 "${remaining}s" tar'* ]]
        [[ "$last" == *'test "$remaining" -gt 0'* ]]
        echo extract >> "$GITEA_FIXTURE_LOG"
        cat >/dev/null
        exit "${GITEA_FIXTURE_EXTRACT_STATUS:-0}"
        ;;
    *'mv -T'*) echo publish >> "$GITEA_FIXTURE_LOG" ;;
    *) exit 1 ;;
esac
FAKE_SSH
cat > "$fixture/bin/pv" <<'FAKE_PV'
#!/bin/bash
set -euo pipefail
test "$1" = -L
test "$2" = 16m
cat
FAKE_PV
chmod u+x "$fixture/bin/"*
export PATH="$fixture/bin:$PATH"
printf '%s\n' /var/tmp/homelab-gitea-archive-rehearsal.A1b2C3d4 > "$fixture/gti-stage"
printf '%s\n' /var/services/homes/test/homelab-gitea-full-1441.A1b2C3d4 > "$fixture/dsm-destination.private.txt"
printf '%s\n' '{"component":"app","archive_version":1441,"completed":true}' > "$fixture/app-copy-terminal.json"
bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 20 ))"
test "$(wc -l < "$GITEA_FIXTURE_LOG")" -eq 5
grep -Fxq stream "$GITEA_FIXTURE_LOG"
grep -Fxq publish "$GITEA_FIXTURE_LOG"

: > "$GITEA_FIXTURE_LOG"
export GITEA_FIXTURE_RESOLVED=/volume1/homes/test/homelab-gitea-full-1441.W9x8Y7z6
if bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 20 ))"; then exit 1; fi
test "$(cat "$GITEA_FIXTURE_LOG")" = resolve

: > "$GITEA_FIXTURE_LOG"
printf '%s\n' '{"component":"app","archive_version":1440,"completed":true}' > "$fixture/app-copy-terminal.json"
if bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 20 ))"; then exit 1; fi
test ! -s "$GITEA_FIXTURE_LOG"

printf '%s\n' '{"component":"app","archive_version":1441,"completed":true}' > "$fixture/app-copy-terminal.json"
printf '%s\n' /var/services/homes/test/../homelab-gitea-full-1441.A1b2C3d4 > "$fixture/dsm-destination.private.txt"
if bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 20 ))"; then exit 1; fi
test ! -s "$GITEA_FIXTURE_LOG"
printf '%s\n' /var/services/homes/test/homelab-gitea-full-1441.A1b2C3d4 > "$fixture/dsm-destination.private.txt"
export GITEA_FIXTURE_RESOLVED=/volume1/homes/test/homelab-gitea-full-1441.A1b2C3d4
if bash "$script" "$fixture" app 1441 "$(( $(date +%s) - 1 ))"; then exit 1; fi
test ! -s "$GITEA_FIXTURE_LOG"

export GITEA_FIXTURE_STALL=1
result=0
bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 3 ))" || result=$?
test "$result" -eq 124
grep -Fxq receive "$GITEA_FIXTURE_LOG"
grep -Fxq stream "$GITEA_FIXTURE_LOG"
if grep -Fxq publish "$GITEA_FIXTURE_LOG"; then exit 1; fi
unset GITEA_FIXTURE_STALL
: > "$GITEA_FIXTURE_LOG"
export GITEA_FIXTURE_EXTRACT_STATUS=124
result=0
bash "$script" "$fixture" app 1441 "$(( $(date +%s) + 20 ))" || result=$?
test "$result" -eq 124
grep -Fxq extract "$GITEA_FIXTURE_LOG"
if grep -Fxq publish "$GITEA_FIXTURE_LOG"; then exit 1; fi
echo 'Seven isolated transfer cases passed'

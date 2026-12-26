#!/bin/bash
set -euo pipefail
umask 077
assets=$(cd -- "$(dirname -- "$0")" && pwd -P)
rehearsal="$assets"
mode=${1:---preflight}
limit=${2:-}
project=/volume1/docker/compose/librespeed
compose_path="$project/docker-compose.yml"
config=/volume1/docker/librespeed
docker=/usr/local/bin/docker
python=/usr/local/bin/python3.13
old=sha256:c95335d82641bfac483cb0bec5c1e5fcbbf1957ec04e2c725619b3fcf25084ff
new=sha256:18a183c9e68c4874b22e1337f063773b22bbd7d994b6b41ddc7dc8a9bc79e8fa

compose() {
    "$docker" compose --project-directory "$project" -p librespeed -f "$compose_path" "$@"
}

identity() {
    "$docker" inspect --format '{{.Id}} {{.Image}} {{.State.StartedAt}} {{.State.Status}}' librespeed
}

contract() {
    "$docker" inspect --format '{{json .HostConfig.PortBindings}} {{.HostConfig.RestartPolicy.Name}} {{index .Config.Labels "com.centurylinklabs.watchtower.enable"}} {{range .Mounts}}{{printf "%s %s %t" .Source .Destination .RW}}{{end}}' librespeed
}

check_idle() {
    local pid
    pid=$("$docker" inspect --format '{{.State.Pid}}' librespeed)
    test "$pid" -gt 0
    test "$(awk '$2 ~ /:0050$/ && $4=="01" {count++} END {print count+0}' "/proc/$pid/net/tcp" "/proc/$pid/net/tcp6")" = 0
}

endpoints() {
    local endpoint
    for endpoint in / /backend/empty.php /speedtest_worker.js; do
        curl -fsS --max-time 4 -o /dev/null -w "$endpoint %{http_code}\n" "http://127.0.0.1$endpoint" || return 1
    done
}

publish_compose() {
    local temporary
    temporary=$(mktemp "$project/.librespeed-compose.XXXXXXXX") || return 1
    if ! cp -p "$compose_path" "$temporary" || ! cat "$1" > "$temporary" ||
        ! mv -f "$temporary" "$compose_path"; then
        rm -f "$temporary"
        return 1
    fi
}

case "$mode" in
    --preflight) ;;
    --apply) [[ "$limit" =~ ^[0-9]+$ ]] && (( limit >= 1 && limit <= 100 ));;
    *) printf '%s\n' 'Use --preflight or --apply with the chosen Volume1 busy percentage.' >&2; exit 2;;
esac
(cd "$assets" && sha256sum --quiet -c SHA256SUMS)
grep -Fqx 'private_fixture_removed=true' "$rehearsal/gti-protected-restore.txt"
cmp "$compose_path" "$assets/compose.before.yml"
initial=$(identity)
test "$( "$docker" inspect --format '{{.Image}} {{.State.Running}}' librespeed)" = "$old true"
incumbent=$( "$docker" inspect --format '{{.Config.Image}}' librespeed)
test "$( "$docker" image inspect --format '{{.Id}}' "$incumbent")" = "$old"
candidate=$("$docker" compose --project-directory "$project" -p librespeed -f "$assets/compose.candidate.yml" config --images)
expected_hash=$("$docker" compose --project-directory "$project" -p librespeed -f "$assets/compose.candidate.yml" config --hash librespeed | awk '{print $2}')
[[ "$expected_hash" =~ ^[0-9a-f]{64}$ ]]
test "$( "$docker" inspect --format '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}{{end}}{{end}}' librespeed)" = "$config"
endpoints
if [[ "$mode" == --preflight ]]; then
    if test "$( "$docker" image inspect --format '{{.Id}}' "$candidate" 2>/dev/null || true)" = "$new"; then
        printf '%s\n' 'candidate_cached=true'
    else
        printf '%s\n' 'candidate_cached=false'
    fi
    printf '%s\n' 'exact_incumbent_config_and_compose_ready=true'
    exit 0
fi
test "$( "$docker" image inspect --format '{{.Id}}' "$candidate")" = "$new"
"$python" -B "$assets/storage_readiness.py" --max-busy-percent "$limit"
test "$(identity)" = "$initial"
cmp "$compose_path" "$assets/compose.before.yml"
check_idle

state=$(mktemp -d /volume1/docker/.librespeed-cutover-633.XXXXXXXX)
printf 'Quiesced data and live receipts: %s\n' "$state"
contract > "$state/contract.before"
identity > "$state/identity.before"

# shellcheck source=infrastructure/nas/librespeed/rollback.sh
source "$assets/rollback.sh"

check_idle
trap rollback ERR
compose stop -t 12 librespeed > "$state/stop.log" 2>&1
test "$( "$docker" inspect --format '{{.State.Status}}' librespeed)" = exited
cp -a "$config" "$state/pre-config"
"$python" "$rehearsal/sqlite-check.py" "$config" > "$state/sqlite.before"
"$python" "$rehearsal/sqlite-check.py" "$state/pre-config" > "$state/sqlite.backup"
cmp "$state/sqlite.before" "$state/sqlite.backup"
"$python" - "$config" "$state/pre-config" <<'PY'
import hashlib, os, sys
from pathlib import Path

def inventory(root):
    records = {}
    for path in [root, *root.rglob("*")]:
        stat = path.lstat()
        details = [stat.st_mode, stat.st_uid, stat.st_gid]
        details.append({key: hashlib.sha256(os.getxattr(path, key, follow_symlinks=False)).hexdigest()
                        for key in os.listxattr(path, follow_symlinks=False)})
        if path.is_symlink():
            details.append(str(path.readlink()))
        elif path.is_file():
            details.append(hashlib.sha256(path.read_bytes()).hexdigest())
        records[str(path.relative_to(root))] = details
    return records

assert inventory(Path(sys.argv[1])) == inventory(Path(sys.argv[2]))
PY
test "$( "$docker" inspect --format '{{.State.Status}}' librespeed)" = exited
cmp "$compose_path" "$assets/compose.before.yml"
publish_compose "$assets/compose.candidate.yml"
touch "$state/candidate-started"
compose up -d --no-deps --pull never librespeed > "$state/up.log" 2>&1
test "$( "$docker" inspect --format '{{.Image}}' librespeed)" = "$new"
contract > "$state/contract.after"
cmp "$state/contract.before" "$state/contract.after"
wait_endpoints > "$state/http.verified"
"$python" "$rehearsal/sqlite-check.py" "$config" > "$state/sqlite.after"
cmp "$state/sqlite.before" "$state/sqlite.after"
test "$( "$docker" inspect --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' librespeed)" = "$expected_hash"
identity > "$state/identity.after"
cat "$state/http.verified"
touch "$state/verified"
trap - ERR

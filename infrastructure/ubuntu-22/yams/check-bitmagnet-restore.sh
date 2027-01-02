#!/bin/bash
set -Eeu -o pipefail
trap 'printf "Restore verification failed at line %s\n" "$LINENO" >&2' ERR
umask 077
if (( $# != 3 )); then
    printf 'Usage: %s RUNTIME PRIVATE_BACKUP_DIRECTORY CPU_CORE\n' "${0##*/}" >&2
    exit 21
fi
runtime=$1
bundle=$(cd -- "$2" && pwd -P) || exit 23
core=$3
[[ "$core" =~ ^[0-9]{1,3}$ ]] || exit 21
limit=2147483648
started=$SECONDS
case "$runtime" in
    podman|/usr/local/bin/docker) ;;
    /var/packages/ContainerManager/target/usr/bin/docker)
        [[ "$bundle" =~ ^/volume1/@bitmagnet-restore\.[A-Za-z0-9]{8}$ ]] || exit 24
        [[ "$(stat -c '%a:%u' "$bundle")" == "700:0" ]] || exit 25
        [[ "$(stat -f -c '%T' "$bundle")" == btrfs ]] || exit 25
        ;;
    *) exit 21 ;;
esac
image=sha256:f67ed0fd71923a18e1e67a6a1a3592056b3b85616fdff9c8dc17ef2ea0ebc729
cd "$bundle"
[[ $(stat -c '%a:%u' .) == "700:$EUID" ]]
for file in bitmagnet.dump source.json SEALED.json fingerprint.sql RESTORE-INPUT.SHA256SUMS; do
    [[ -f "$file" && ! -L "$file" && $(stat -c '%a:%u' "$file") == "600:$EUID" ]]
done
[[ ! -e bitmagnet.dump.partial && ! -L bitmagnet.dump.partial ]]
expected_files=$(printf '%s\n' SEALED.json fingerprint.sql source.json)
manifest_files=$(sed -nE 's/^[a-f0-9]{64}  ([A-Za-z.]+)$/\1/p' RESTORE-INPUT.SHA256SUMS | LC_ALL=C sort)
[[ $(wc -l < RESTORE-INPUT.SHA256SUMS) -eq 3 && "$expected_files" == "$manifest_files" ]]
sha256sum -c --quiet RESTORE-INPUT.SHA256SUMS
jq -e --slurpfile sealed SEALED.json '. == $sealed[0]' source.json >/dev/null
archive_identity=$(stat -c '%d:%i:%s:%y:%z' bitmagnet.dump)
[[ $(stat -c '%s' bitmagnet.dump) == $(jq -er '.bytes|select(type=="number" and .>0)' source.json) ]]
archive_digest=$(sha256sum bitmagnet.dump | awk '{print $1}')
[[ "$archive_digest" == $(jq -er '.sha256|select(test("^[a-f0-9]{64}$"))' source.json) ]]
[[ "$("$runtime" image inspect --format '{{.Id}}' "$image" | sed 's/^sha256://')" == "${image#sha256:}" ]]
mkdir restore-attempt
mkdir restore-attempt/data
work="$bundle/restore-attempt"
name="bitmagnet-restore-${bundle##*.}"
[[ "$name" =~ ^bitmagnet-restore-[A-Za-z0-9]{8}$ ]]
checksum_name="$name-checksums"
cleanup() {
    local code=$?
    local candidate
    trap - EXIT
    for candidate in "$checksum_name" "$name"; do
        if [[ $("$runtime" container inspect --format '{{index .Config.Labels "local.homelab.test"}}' "$candidate" 2>/dev/null) == "$name" ]]; then
            "$runtime" rm -f "$candidate" >/dev/null || code=18
        fi
    done
    exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
container=$("$runtime" run -d --pull=never --network none --name "$name" \
    --label "local.homelab.test=$name" --cpuset-cpus "$core" --memory "$limit" \
    --mount "type=bind,src=$work/data,dst=/var/lib/postgresql/data" \
    --env POSTGRES_HOST_AUTH_METHOD=trust \
    --env 'POSTGRES_INITDB_ARGS=--locale=en_US.utf8 --encoding=UTF8 --data-checksums' "$image")
[[ $("$runtime" inspect --format '{{.HostConfig.NetworkMode}}' "$container") == none ]]
[[ $("$runtime" inspect --format '{{len .Mounts}}' "$container") == 1 ]]
[[ $("$runtime" inspect --format '{{.HostConfig.CpusetCpus}}' "$container") == "$core" ]]
[[ $("$runtime" inspect --format '{{.HostConfig.Memory}}' "$container") == "$limit" ]]
[[ $("$runtime" exec "$container" cat /proc/self/status | awk '/^Cpus_allowed_list:/{print $2}') == "$core" ]]
effective_memory=$("$runtime" exec "$container" sh -c 'if test -r /sys/fs/cgroup/memory.max; then cat /sys/fs/cgroup/memory.max; else cat /sys/fs/cgroup/memory/memory.limit_in_bytes; fi')
test "$effective_memory" = "$limit"
docker_pg() { "$runtime" exec -i -u postgres "$container" "$@"; }
for ((attempt = 0; attempt < 30; attempt++)); do
    if docker_pg pg_isready -q -h 127.0.0.1; then break; fi
    sleep 1
done
docker_pg pg_isready -q -h 127.0.0.1
docker_pg pg_restore --exit-on-error --create --dbname=postgres < bitmagnet.dump > "$work/restore.private.log" 2>&1
docker_pg psql -XAtq -v ON_ERROR_STOP=1 -d bitmagnet < fingerprint.sql > "$work/restored.private.json"
jq -e --slurpfile restored "$work/restored.private.json" '.fingerprint == $restored[0]' source.json >/dev/null
result=$(docker_pg psql -XAtq -v ON_ERROR_STOP=1 -d bitmagnet -c "
SELECT jsonb_build_object('database_size_bytes',pg_database_size(current_database()),
   'database_available',NOT pg_is_in_recovery(),'data_checksums',current_setting('data_checksums')='on',
   'invalid_indexes',(SELECT count(*) FROM pg_index WHERE NOT indisvalid));")
jq -e '.database_available and .data_checksums and .database_size_bytes > 0 and .invalid_indexes == 0' <<< "$result" >/dev/null
"$runtime" stop -t 75 "$container" >/dev/null
[[ $("$runtime" inspect --format '{{.State.ExitCode}}' "$container") == 0 ]]
checksum_container=$("$runtime" create --pull=never --network none --read-only \
    --name "$checksum_name" --label "local.homelab.test=$name" --log-driver json-file \
    --cpuset-cpus "$core" --memory "$limit" \
    --user postgres --mount "type=bind,src=$work/data,dst=/var/lib/postgresql/data,ro=true" \
    --entrypoint /bin/sh "$image" -ec 'exec pg_checksums --check -D /var/lib/postgresql/data')
"$runtime" start "$checksum_container" >/dev/null
checksum_status=$("$runtime" wait "$checksum_container")
"$runtime" logs "$checksum_container" > "$work/page-check.private.log" 2>&1
[[ "$checksum_status" == 0 ]]
grep -Eq '^Bad checksums:[[:space:]]+0[[:space:]]*$' "$work/page-check.private.log"
blocks=$(awk -F: '$1 == "Blocks scanned" {gsub(/[[:space:]]/,"",$2); print $2}' "$work/page-check.private.log")
[[ "$blocks" =~ ^[1-9][0-9]*$ ]]
[[ $(stat -c '%d:%i:%s:%y:%z' bitmagnet.dump) == "$archive_identity" ]]
jq -c --argjson core "$core" --argjson memory_bytes "$limit" --argjson blocks "$blocks" \
    --argjson seconds "$((SECONDS - started))" \
    '. + {restored_fingerprint_matches:true,archive_readonly:true,network_none:true,
          postgresql_clean_shutdown:true,physical_checksums_verified:true,checked_blocks:$blocks,
          assigned_cpu:$core,memory_limit_bytes:$memory_bytes,seconds:$seconds}' \
    <<< "$result" > "$work/acceptance.json"
cat "$work/acceptance.json"

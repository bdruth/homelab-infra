#!/bin/bash
set -euo pipefail
umask 077

if [[ "$#" -ne 3 || ! "$2" =~ ^[a-f0-9]{64}$ || ! "$3" =~ ^[0-9]+$ ]]; then
    printf 'Usage: sudo %s BACKUP.tar.gz SHA256 SNAP_REVISION\n' "$0" >&2
    exit 2
fi

archive=$(realpath -- "$1")
filename=$(basename -- "$archive")
snap="/snap/microk8s/$3"
if [[ "$EUID" -ne 0 || ! "$filename" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*\.tar\.gz$ || ! -f "$archive" ||
      ! -x "$snap/bin/k8s-dqlite" || ! -f "$snap/scripts/wrappers/dbctl.py" ]]; then
    printf 'Run as root on GTi with a MicroK8s backup and its installed snap revision.\n' >&2
    exit 2
fi

digest() {
    sha256sum < "$1" | cut -d' ' -f1
}

record_live() {
    local readiness
    systemctl show -p InvocationID -p MainPID \
        snap.microk8s.daemon-kubelite.service snap.microk8s.daemon-k8s-dqlite.service
    readiness=$(timeout 15 microk8s kubectl get --raw=/readyz)
    [[ "$readiness" == ok ]]
    printf '%s\n' "$readiness"
}

if [[ "$(digest "$archive")" != "$2" ]]; then
    printf 'Backup checksum does not match.\n' >&2
    exit 1
fi

stage=$(mktemp -d /var/tmp/gti-dqlite-check.XXXXXXXX)
trap 'rm -rf --one-file-system -- "$stage"' EXIT
mkdir "$stage/source"
copy="$stage/source/$filename"
cp -- "$archive" "$copy"
test "$(digest "$copy")" = "$2"
record_live > "$stage/live.before"

status=0
nice -n 10 timeout --kill-after=10 300 \
    unshare --mount --net --pid --fork --kill-child --mount-proc \
    /bin/bash -s -- "$stage" "$copy" "$snap" "$(readlink /proc/self/ns/net)" \
    > "$stage/fixture.log" 2>&1 <<'FIXTURE' || status=$?
set -euo pipefail
umask 077
cd "$1"
archive=$2
export SNAP=$3
printf '%s\n' 'archive validation' > phase
test "$(readlink /proc/self/ns/net)" != "$4"
mount --make-rprivate /
mkdir hidden
mount --bind "$PWD/hidden" /var/snap/microk8s
mount -t tmpfs -o mode=0700,nosuid,nodev tmpfs /run

python3 -I - "$archive" <<'PY'
from pathlib import Path, PurePosixPath
import sys
import tarfile

root = PurePosixPath(Path(sys.argv[1]).name.removesuffix(".tar.gz"))
with tarfile.open(sys.argv[1], "r:gz") as backup:
    names = set()
    for member in backup:
        path = PurePosixPath(member.name)
        assert path not in names, "duplicate archive member"
        names.add(path)
        if path == root:
            assert member.isdir()
        else:
            assert member.isfile() and path.parent == root and path.suffix in (".key", ".data")
    assert root in names and len(names) > 1
PY

printf '%s\n' 'isolated dqlite startup' > phase
ip link set lo up
test "$(ip -o link | cut -d: -f2 | tr -d ' ')" = lo
# dqlite needs a non-loopback address. Create both ends inside this namespace.
ip link add witness0 type veth peer name witness1
sysctl -qw net.ipv6.conf.witness0.disable_ipv6=1 net.ipv6.conf.witness1.disable_ipv6=1
ip addr add 192.0.2.2/30 dev witness0
ip link set witness0 up
ip link set witness1 up
test -z "$(ip route show default)"
test -z "$(ip -6 route show default)"

export SNAP_DATA="$PWD/snapdata" SNAP_COMMON="$PWD/common" HOME="$PWD/home" TMPDIR="$PWD/tmp"
backend="$SNAP_DATA/var/kubernetes/backend"
endpoint="unix://$backend/kine.sock:12379"
mkdir -p "$HOME" "$TMPDIR" "$SNAP_COMMON" "$SNAP_DATA/credentials" "$SNAP_DATA/var/lock" "$backend"
touch "$SNAP_DATA/var/lock/ha-cluster"
printf '{}\n' > "$SNAP_DATA/credentials/client.config"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=isolated-dqlite \
    -addext subjectAltName=DNS:isolated-dqlite -keyout "$backend/cluster.key" -out "$backend/cluster.crt"
"$SNAP/bin/k8s-dqlite" --storage-dir "$backend" --listen "$endpoint" > daemon.log 2>&1 &
child=$!
trap 'kill "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true' EXIT
for attempt in {1..50}; do
    kill -0 "$child"
    if test -S "$backend/kine.sock:12379"; then break; fi
    sleep 0.2
done
test -S "$backend/kine.sock:12379"

printf '%s\n' 'backup and restore' > phase
wrapper="$SNAP/scripts/wrappers/dbctl.py"
python3 "$wrapper" backup -o "$PWD/empty.tar.gz"
python3 "$wrapper" restore "$archive"
python3 "$wrapper" backup -o "$PWD/roundtrip.tar.gz"

printf '%s\n' 'restored key and value verification' > phase
python3 -I - "$archive" empty.tar.gz roundtrip.tar.gz "$(basename "$SNAP")" <<'PY' > acceptance.json
import hashlib
import json
from pathlib import PurePosixPath
import sys
import tarfile


def index(path):
    keys = {}
    values = {}
    with tarfile.open(path, "r:gz") as backup:
        for member in backup:
            if not member.isfile():
                continue
            name = PurePosixPath(member.name)
            with backup.extractfile(member) as stream:
                if name.suffix == ".key":
                    assert name.stem not in keys
                    keys[name.stem] = stream.read()
                else:
                    assert name.suffix == ".data" and name.stem not in values
                    values[name.stem] = hashlib.file_digest(stream, "sha256").hexdigest()
    assert keys.keys() == values.keys() and len(set(keys.values())) == len(keys)
    return {key: values[entry] for entry, key in keys.items()}


source, empty, restored = map(index, sys.argv[1:4])
assert set(empty) == {b"/registry/health"}
assert source == restored, "restored datastore differs from input"
resources = ("customresourcedefinitions", "persistentvolumes", "persistentvolumeclaims")
counts = {
    name: sum(name.encode() in key.split(b"/")[2:-1] for key in source if key.startswith(b"/registry/"))
    for name in resources
}
assert all(counts.values()), "GTi backup is missing an expected resource group"
print(json.dumps({"snap_revision": int(sys.argv[4]), "restored_entries": len(restored),
                  "selected_resource_counts": counts, "key_and_value_sha256_parity": True}, sort_keys=True))
PY
FIXTURE

record_live > "$stage/live.after"
cmp "$stage/live.before" "$stage/live.after"
test "$(digest "$archive")" = "$2"

if [[ "$status" -ne 0 ]]; then
    printf 'Isolated restore check failed during %s (exit %s).\n' "$(cat "$stage/phase" 2>/dev/null || printf setup)" "$status" >&2
    exit "$status"
fi
cat "$stage/acceptance.json"

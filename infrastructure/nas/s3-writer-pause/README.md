# Scheduled S3 writer pause

Use this controller during an approved MinIO migration window. It manages
`sync.yml` in amazon-to-monarch, `poll.yml` and `watch.yml` in
award-flight-researcher, `infrastructure-deploy.yml` in homelab-infra, and
the Pi-hole Blue backup cron. Green must have no backup cron or running backup.

The Amazon-to-Monarch sync writes its state to the MinIO
`amazon-to-monarch` bucket. Its separate test workflow can continue during the
hold. Verify restored workflow states, then observe the next ordinary sync
after migration. A manual sync would contact the financial providers.

Use one operator checkout and keep the journal and saved plan in the same
private directory throughout the window. The controller uses the existing
`gitea.cusack-ruth.name` login in `tea` and the checked-in Pi-hole SSH host keys.

## Qualify the RustFS storage layout

The Synology MinIO source uses four containers with two data paths each. All
eight paths form one erasure set on the same Btrfs volume. Keep that layout
together for source recovery. RustFS 1.1.0 refused to start in isolated tests
with eight directories on one device and with two local directories per peer
on one device. Use separate physical drives for a RustFS erasure-coded layout.
See the [RustFS storage guidance](https://docs.rustfs.com/en/installation/requirement/checklists/hardware-checklists).

For the Synology rehearsal, use one dedicated RustFS data directory mounted
at `/data` and set `RUSTFS_VOLUMES=/data`. Keep it separate from the MinIO drive
paths and the protected recovery copies. The earlier isolated Synology test
restored all seven buckets into one directory on RustFS 1.0.7. This layout
relies on the Synology storage pool for disk redundancy and on independent
backups for recovery from pool loss.

Before pausing writers, qualify the exact target release on Synology during a
quiet storage window. Use a disposable working copy of the prior target and
require authenticated read, write, and restart checks. Verify the complete
seven-bucket inventory, version mappings, delete markers, and an independent
restore. Keep the original MinIO stack and the sealed recovery copies for
rollback. Verify the target on Synology before seeking production cutover
approval.

Create the disposable working copy in a private root-owned directory named
`/volume1/@rustfs-native-rehearsal.XXXXXXXX`. Mount only its `data` directory
at `/data`, use Docker network mode `none`, and bind RustFS to
`127.0.0.1:9000` inside the container. Name the container
`rustfs-rehearsal-XXXXXXXX` and label it `homelab.rustfs.rehearsal=true`.
Use a root-owned mode 0600 `verification-auth.json` in the working copy with
`access_key` and `secret_key` fields for the rehearsal account.

After a clean candidate restart, run the complete readback inside the
admitted quiet window. Use Python 3.13 on Synology and the verified Boto3 SDK
path. Supply the full image ID from the verified archive and both sealed
version maps that match the expected inventory.

```sh
PYTHONPATH="$sdk" /usr/local/bin/python3.13 -s rustfs_rehearsal.py \
  --copy-root "$work" --image-id "$image_id" \
  --mapping "$main_restore/version-map.jsonl" \
  --mapping "$restic_restore/version-map.jsonl" \
  --expected-inventory "$inventory" --seconds 3600
```

The verifier opens the running fixture's private network only and uses
read-only S3 operations. It compares the complete listing before streaming
and hashing all mapped payloads. Use the inventory from the verified restore
receipt and keep the emitted summary with the restart and write-test evidence.

## Read-only preflight

Run from this directory with the authorized Gitea login and root SSH access to
both Pi-holes.

```sh
umask 077
work=$(mktemp -d)
python3 fence.py plan > "$work/plan.json"
```

Review the workflow revisions and states, active runs, and the expected Blue
cron digest. Refresh the plan immediately before pausing. Coordinate any
concurrent edits to these workflows or the crontabs with the operator holding
the migration window. Plans must include every current workflow. A journal
from before the Amazon-to-Monarch writer was added can still restore its
recorded states. A valid hold requires a fresh plan and pause for the
current scope.

## During the approved window

```sh
python3 fence.py pause --expected-plan "$work/plan.json" --journal "$work/journal.json"
python3 fence.py check-held --journal "$work/journal.json"
```

The pause records and disables active workflows before removing the exact
managed Blue cron entry. It preserves pre-disabled workflows. In-flight jobs
and backup processes finish normally. After the pause operations, allow up to
240 seconds to establish 75 consecutive seconds with the expected workflow
revisions, disabled states, paused cron digest, and no active writers listed
by this controller.

Keep independent write controls in place for manual OpenTofu operations,
AppFlowy, previously issued upload URLs, and other S3 clients. Follow the
[AppFlowy gateway drain procedure](../../asrock-nuc/appflowy/README.md) where
applicable. Run `check-held` immediately before final sync and keep the writer
controls in place through storage verification.

### Tailnet DNS reconciler

Copy the reviewed bundle to a private root-owned directory on the Tailnet DNS
host and run the commands there as root. The installed resolver backend and
root-only credentials supply the HTTPS state check. Capture the expected timer
state before the approved window.

```sh
umask 077
work=$(mktemp -d)
python3 tailnet_dns.py plan > "$work/tailnet-plan.json"
```

During the window, coordinate manual resolver starts and DNS guest rebuilds
with the operator holding the storage fence. Pause the timer, allow any running
oneshot to drain, and check the hold again immediately before final sync.

```sh
python3 tailnet_dns.py pause --expected-plan "$work/tailnet-plan.json"
python3 tailnet_dns.py check-held
```

The hold uses HTTP HEAD on the configured state object and its OpenTofu
`.tflock`. It accepts HTTP 200 for the state and HTTP 404 for the lock while
the service stays inactive. A new service invocation, timer restart, pending
job, boot change, or changed configuration invalidates the hold. Keep the shared
S3 ingress fence and other writer controls in place through final sync.

After storage verification or rollback, run `python3 tailnet_dns.py restore`.
The controller starts the timer only if it was initially active and verifies
the original enablement. Keep the private journal at
`/var/lib/homelab-tailnet-dns-cutover/timer.json` for recovery if the boot or
configuration changes during the window.

### MinIO ingress drain

Use `nginx_drain.py` on the Synology host as root with the existing
`minio-s3-nginx-1` proxy. Save the original worker identities immediately
before applying the reviewed ingress fence.

```sh
umask 077
work=$(mktemp -d)
python3 nginx_drain.py capture > "$work/nginx-before.json"
```

After applying the fence through the migration procedure, use fresh
connections to verify reads still work and writes receive HTTP 503. Pass the
SHA-256 of the reviewed fence configuration, computed from the staged file
before it was installed.

```sh
python3 nginx_drain.py check --before "$work/nginx-before.json" \
  --expect-config-sha256 "$fence_sha256"
```

The check requires the same host boot and proxy master, new workers only, the
expected mounted configuration, and zero in-flight TCP connections to the S3
and console upstream ports. Exit 1 indicates a failed drain condition. Exit 2
means the check could not observe or validate its inputs. Repeat the check
before taking the final source inventory. Keep the write fence in place
between checks.

### Direct backend connections

On the Synology host, run the read-only check as root alongside the Nginx
drain check. Stage `minio_direct_clients.py`, `minio_multipart.py`, and
`nginx_drain.py` together.

```sh
timeout 30 python3 minio_direct_clients.py
```

The check verifies dedicated network namespaces, an exclusive source bridge,
and no backend host port publications. It counts active TCP connections to
the source API and console on each backend. Connections from other MinIO
nodes are expected. Remaining proxy or direct client connections exit 1 and an
unverified topology exits 2. Use `--observe` to report counts during ordinary
operation. Repeat the drain checks immediately before stopping the source
nodes. Keep independent writer controls in place throughout the cutover.

### Pending multipart uploads

After the writer and ingress drains, run the native check on the Synology host
as root while all four source nodes are healthy. It verifies the pinned
container image, each active volume binding and its native device and inode.
It reports counts from the eight `.minio.sys/multipart` directories without
reading object contents. The pinned MinIO image returned an empty bucket-wide
listing after restart while pending uploads were still present on disk.

```sh
timeout 60 python3 minio_multipart.py
```

Run the RustFS check against the qualified, write-fenced target over verified
HTTPS. Use Boto3 and an authorized AWS credential profile that permits
`ListBucketMultipartUploads` for every admitted bucket. Set `AWS_CA_BUNDLE`
to the trusted CA bundle if the endpoint uses a private CA. Use the bucket list
from the reviewed migration inventory, one exact bucket name per line, and its
previously recorded SHA-256 digest.

```sh
timeout 180 python3 rustfs_multipart.py --endpoint "$rustfs_https_origin" \
  --region "$s3_region" --bucket-file "$reviewed_bucket_file" \
  --bucket-file-sha256 "$reviewed_bucket_sha256"
```

The target check follows both S3 continuation markers and rejects partial or
filtered results. Both commands exit 0 when the complete inventory is clear,
1 when pending uploads are present, and 2 when the inventory is incomplete.
Treat every nonzero exit, including a timeout, as a stop. Resolve pending
uploads with the owning clients before proceeding. Keep the write fences in
place while taking the source checkpoint and verifying the target.

### Final source checkpoint

During the approved storage migration, after the live writer, ingress, and
multipart checks pass, pause the MinIO Compose loop and keep it paused. Stop
all four source nodes through the planned cutoff. This also stops MinIO's
internal lifecycle workers. Leave the nginx fence and other writer holds in
place. Run the following on Synology as root with the reviewed checks staged
together.

```sh
(
  set -eu
  umask 077
  work=$(mktemp -d /volume1/@homelab-minio-cutover.XXXXXXXX)
  python3 minio_checkpoint.py arm "$work/source" > "$work/armed.json"
  sleep 1
  /sbin/btrfs subvolume snapshot -r /volume1/docker "$work/source"
  python3 minio_checkpoint.py verify "$work/armed.json" > "$work/verified.json"
  printf 'Verified checkpoint workspace %s\n' "$work"
)
```

Stop if any command fails. The one-second wait accounts for the resolution
of the Btrfs creation timestamp. The check requires the same stopped
container generations and exact Docker share, a fresh read-only snapshot
with the expected parent UUID, and all eight drive directories with a clear
native multipart inventory. Nested subvolumes and separate mounts under a
drive would leave data out of the snapshot, so they block verification.

Keep the snapshot and proof in the root-only workspace. The snapshot contains
the entire Docker share on the same NAS. Use only the eight recorded MinIO
drive paths to prepare the isolated recovery copy. Verify the full source
inventory from that copy before writing the final delta to RustFS. Keep the
independent offsite recovery evidence. This checkpoint belongs to the
storage cutover procedure and does not participate in Task 14 or Task 19.

### Reseed a bucket when incremental replay cannot preserve its history

Use a clean replay when a seeded history has expired from the source or when
a versioned source has legacy null versions. Preserve the original seed and
version map as a read-only recovery copy.

Use fresh SDK clients in the checked private namespace for the isolated MinIO
checkpoint and the separate RustFS working copy. The working copy must contain
only the other verified seed buckets. Import the following functions into the
reviewed rehearsal runner with its existing deadline, source, target, and
writer-fence checks in `checkpoint`.

```python
from clean_replay import plan_replay, replay

plan = plan_replay(source, buckets_to_reseed, checkpoint)
receipt = replay(
    source, target, plan, private_workspace, checkpoint,
    existing_buckets=verified_seed_buckets,
)
```

The replay qualifies historical null reads, preserves headers, tags and
multipart layout, and checks exact read-back, version order and visibility.
It compares the source inventory before and after the copy and checks that the
other seeded buckets stay unchanged. It seals `version-map.jsonl` with `SHA256SUMS` after verification. A suspended source or ambiguous inventory stops the replay. Treat
`version-map.partial.jsonl` as diagnostic data and retry with a fresh isolated
working copy if needed.

Keep writer and ingress holds through verification. Use the fresh map for the
reseeded bucket. Keep the earlier map with the old recovery copy and verify its
expired source versions are still readable there.

## Restore writer state

```sh
python3 fence.py restore --journal "$work/journal.json"
```

Restore after accepting the new storage origin or finishing the storage
rollback. A failed pause attempts restoration using the same journal. Keep
the journal if restoration reports a changed workflow or unrelated cron edit.
Review the saved prior state and the live change before enabling that writer.
Recheck the restored schedules and watch the next ordinary jobs.

## Regression test

With a Python virtual environment active, run these commands from this
directory. The same suite runs on pull requests and pushes to main.

```sh
python3 -m pip install --require-hashes --only-binary=:all: -r test-requirements.txt
AWS_EC2_METADATA_DISABLED=true python3 -B -m unittest discover -v
```

The suite covers workflow and cron state, the Tailnet DNS timer and state lock,
direct MinIO clients, the ingress drain, multipart inventory, and restore
comparison. Tests use fixtures and mocked S3 clients.

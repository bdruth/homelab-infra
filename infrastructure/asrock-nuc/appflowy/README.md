# AppFlowy restore checks

The Asrock AppFlowy build uses an S3 object for an active collab when its database
row has no inline bytes. Attachment verification alone does not cover those
collabs. Run this check against the archived objects from the same backup set
as the database dump. A restore that supplements the archive from live S3 does
not verify the backup.

After verifying the backup checksums and restoring the database into the
isolated AppFlowy test stack, export the required collabs from that restored
database. Keep the export and the manifest in private scratch.

```sql
SELECT coalesce(json_agg(json_build_array(workspace_id, oid)), '[]')
FROM af_collab
WHERE deleted_at IS NULL AND coalesce(len, 0) = 0;
```

Save the single JSON result as `restored-collabs.json`. The archive manifest
is a JSON array with an entry for each saved object. Each entry contains its
S3 `key`, its local `file` basename relative to the manifest directory, and
the SHA-256 of its compressed bytes in `sha256`.

```sh
python3 check-offloaded-collabs.py restored-collabs.json archive/manifest.json
```

The check uses Python 3 and `zstd`. It reports aggregate counts and
fails if a required object is absent, its bytes differ from the recorded digest,
or the compressed object cannot be opened. A failure can identify a gap that
already existed in the source data. Keep it visible and verify recovered
documents through the isolated AppFlowy API before treating the restore as sound.

## Asrock reboot

During an attended Asrock reboot, stop AppFlowy and its publication reader
before starting the host shutdown. In the Dec 29 reboot, systemd began
stopping the web container's scope before the AppFlowy stop unit ran. The
web container then exited with code 137. A normal Podman stop of the same
web image exited cleanly in isolation.

```sh
sudo systemctl stop appflowy-publish.service appflowy-boot.service
sudo podman ps -a --filter label=com.docker.compose.project=appflowy-cloud \
  --format '{{.Names}} {{.State}} {{.ExitCode}}'
```

Check that the eight containers in the running baseline stopped cleanly
before rebooting. The AI container is already stopped. If a stop fails,
inspect the exact unit and container before proceeding. After boot, confirm
the ordered startup, PostgreSQL and GoTrue health, and both the published
AppFlowy health and publication routes.

## Legacy mobile health and published snapshots

Asrock runs the legacy AppFlowy Cloud API. Keep this exact rewrite inside its
existing `location /api` in `nginx/nginx.conf` so mobile setup reaches the
backend's health endpoint.

```nginx
rewrite ^/api/health$ /health break;
```

For the Public workspace, see the [publication setup and recovery guide](publication/refresh/README.md).
The gateway forwards the namespace's document snapshot requests to the
read-only reader. The reader rechecks Cloud publication state on every request.
Saved body edits are refreshed automatically, including for newly published
documents. Keep unpublished content and other workspaces outside this route.

In AppFlowy Legacy use **Settings → Sites → Published Pages → … → Copy Link**
or the link icon on **Share → Publish**. The Share tab's collaboration link
opens the signed-in editor. Test a public link signed out and verify the body
renders. The HTML shell can return 200 even when the snapshot is missing.

See [public navigation](publication/navigation/README.md) to restore the
expanded General folder on desktop and mobile.

## Gateway image

Merge `nginx.override.yml` into the existing host Compose override to restore
the AppFlowy gateway image. Compare the rendered `nginx` service with the
running gateway configuration. After recreating the gateway during recovery,
run `nginx -t` and verify AppFlowy health and the public publication route.

## Redis persistence

Merge `redis.override.yml` into the existing host Compose override. For the
first cutover, stop Redis and copy its final `/data/dump.rdb` into the new
`redis_data` volume before recreating the service. Keep a private copy of
that RDB and the original image for rollback. Redis carries AppFlowy delivery
state, including consumer groups and their pending entries.

## PostgreSQL minor update

Merge the image from `postgres.override.yml` into the host's existing
Compose override. Compare both rendered models to confirm that only the
PostgreSQL image changes. Keep the current database volume and init bind.

Before maintenance, verify a fresh PostgreSQL base backup including its WAL
and consume a copy with the original image. Compare saved table and sequence
data after starting the candidate and after restarting it. Check vector
queries and the index types named in the PostgreSQL 16.16 release notes.

Keep application writers fenced during the database change. First verify
PostgreSQL 16.16 with the existing pgvector catalog and the composite type check
enabled. The original image can reopen the same volume at this point. Once the
candidate passes, apply `ALTER EXTENSION vector UPDATE TO '0.8.7'` while the
writers are still fenced. Keep the verified pre-change recovery copy available
through acceptance. Reopen the application, then verify AppFlowy health, sign-in
routes, and the scheduled publication refresh.

## Storage cutover admission and drain

Use this during an approved AppFlowy storage window. Fence the Asrock gateway
because LAN clients can reach it directly over both HTTP and HTTPS. Keep the
independent publication reader running while Cloud and Worker drain.

Save the exact gateway configuration and its checksum in private scratch.
Generate a maintenance candidate from that original on the gateway host.

```sh
python3 render-gateway-fence.py < nginx.original.conf > nginx.fenced.conf
```

The candidate returns HTTP 503 for new application requests through the
gateway. Only GET and HEAD to the configured publication snapshot routes pass the fence.
The reader still requires live Cloud verification.
The separate nginx status listener remains available for observation. Review
the diff and validate the candidate with the gateway's exact nginx image
before making a live change. If the source shape has changed, inspect the
listeners and the publication route before rendering again.

The gateway mounts `nginx.conf` as a single file. A rename on the host changes
the file at that path but leaves the container reading the old inode.
Reconfirm the mount, checksum and inode from both sides before a controlled
same-inode update. Keep the verified original ready to restore. Validate the
mounted copy with `nginx -t` and verify its digest inside the container before
reloading. Check both gateway entry points after the reload. Confirm that the
snapshot returns the saved bytes and that a new API request and a new
WebSocket upgrade each return HTTP 503.

Capture the pre-reload nginx worker identities. Existing connections,
including WebSockets, can continue on an old worker after the new workers
start refusing requests. Require the old worker generation to exit and the
Cloud transport connections to drain. Abort and restore the original config
if either remains active when the drain deadline expires. Then verify the
AppFlowy Redis groups, durable tasks and outboxes before stopping Cloud and
Worker. Treat a pending delivery as work even when its database row reports
completion.

Keep the separate S3 write fence active to cover previously issued signed
upload URLs. For rollback, restore the verified original on the mounted
inode, validate and reload it, then confirm normal API admission and compare
the published snapshot bytes again.

## AppFlowy published-page refresh retries

The Asrock refresh service reads the saved document from object storage.
The public endpoint independently serves the last verified snapshot. The
normal refresh timer invokes the service approximately every 30 seconds.

The multi-page refresher includes the storage backoff. Install it with
the systemd drop-in as described in the publication guide. The compatibility
script `publication/render-refresh-backoff.py` can also apply the backoff
to the original single-page source for rollback.

An S3 HTTP 502, 503 or 504 records a temporary failure and leaves the saved
snapshot in place. The existing timer skips refresh work until the retry
marker is at least 90 seconds old. Other errors follow the original
failure path and the next ordinary timer invocation. After a backup,
verify that normal refreshes resume and the public snapshot still matches
the saved document.

## GoTrue shutdown on Asrock

The pinned GoTrue image starts authentication through `/start.sh`. The
replacement script keeps the vendor migration and bootstrap logic and uses
`exec ./auth` so GoTrue receives the container stop signal directly.

Before applying the override to a different image, compare that image's
`/start.sh` and qualify the same change on an isolated stack. For the tested
image, the original script SHA-256 is
`310225f71cfbe4e4f6483e1196b87b87dfcb283765e8472660e2c341ee07450b`.

Extract `/start.sh` from the pinned image and pipe it into
`python3 render-gotrue-start.py`. Install the generated script as root-owned
mode 0755 at
`/opt/appflowy-gotrue/start.sh` and merge the service bind from
`gotrue.override.yml` into the host's existing Compose override. Review the
rendered diff, then recreate only `gotrue` with `--no-deps` and no image pull.
Check that GoTrue is PID 1, its health endpoint responds, and AppFlowy continues
to answer workspace requests. To roll back, restore the original override and
recreate only `gotrue` again with the same pinned image.

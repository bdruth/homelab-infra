# AgentsView LXC pilot

This standalone OpenTofu stack uses the shared LXC module to create the
`agentsview-pilot` guest on `imac-pro-pve`. It uses the usual Proxmox and
MinIO credentials and a dedicated state key. Run the stack manually.

From the repository root, with the homelab credentials in the environment:

```sh
export TF_VAR_ssh_public_keys="$(cat ~/.ssh/id_rsa.pub)"
tofu -chdir=infrastructure/agentsview init -backend-config=config.s3.tfbackend
tofu -chdir=infrastructure/agentsview plan -out=/path/to/private/agentsview.tfplan
tofu -chdir=infrastructure/agentsview apply /path/to/private/agentsview.tfplan
tofu -chdir=infrastructure/agentsview output container_id
```

Use the guest's Proxmox network interface view to find its DHCP address.
Verify the guest's SSH host key against the Proxmox console, then configure
the guest from the repository root:

```sh
ansible-playbook -i '<guest-ip>,' -u root services/agentsview/pilot.yml
```

The playbook installs the pinned native binary and restricts TCP 8080 to
loopback and the beelink proxy. It generates a separate staging token.

The pin is `agentsview_pilot_version` in `pilot.yml`. CT104 runs 0.52.0
since December 21, 2026. Version 0.52 changes `sessions.db` in a way older
releases cannot read, so never lower the pin. Use the
[side-by-side staging procedure](#staging-a-schema-changing-upgrade) for a
schema-changing upgrade. The 0.46.1 to 0.52.0 upgrade
spent about 20 minutes in startup maintenance and then nearly 3 hours
re-reading all sessions. New transcripts are not indexed during that time,
so the ingestion check reports them as overdue.

The playbook sets `sync_idle_after = "0"`. Since 0.47 AgentsView otherwise
pauses indexing after 10 minutes without an HTTP request, and transcripts
arrive while nobody is browsing.

The playbook only checks the `[vector]` settings in `/data/config.toml`
against `agentsview_pilot_vector`. It does not write them, because
AgentsView rewrites the file with its own encoder. Semantic search uses
`nomic-embed-text` at 256 dimensions from Ollama on beelink-gti. Changing
the model, dimension, prefixes or input size makes the index stale until a
new generation is built, which took about 8 hours on one RTX 3070. Edit the
block by hand with the service stopped and keep a backup.

The playbook does not restart the service. Restart `agentsview-pilot` after
a change to the unit or to `config.toml`.

Seed `/data` and `/sources` from a consistent copy of the archive. Include
both databases with any corresponding WAL files and the assets directory.
SQLite recreates the shared memory files. Use the two managed source and
vector blocks from the NAS configuration, preserving the source paths and
machine keys. Then change the vector block to match `agentsview_pilot_vector`
in `pilot.yml`, because the NAS index still uses 768 dimensions. Leave the NAS daemon records, locks, logs, and credentials
behind. After both copies finish, set ownership to `agentsview:agentsview`
and create `/data/.pilot-ready` before starting `agentsview-pilot.service`.

The data volume is included in Proxmox backups. The source volume is a
replaceable mirror of the raw NAS archive and is excluded from guest
backups. A snapshot-mode `vzdump 104 --storage synology1 --compress zstd`
includes both the root filesystem and `/data`. For an isolated restore,
restore only those volumes to a spare CT ID, remove all guest network
interfaces before starting it, and add `--no-sync` to the restored copy's
service command. This lets it open and search the restored index without
reconciling it against an empty source directory.

Deploy `services/agentsview/mirror.yml` and
`services/agentsview/index-relay.yml` with inventory groups
`agentsview_lxc` (the pilot) and `nas_hosts` (Synology). The mirror pulls
files as the AgentsView service user and never deletes archived sources.
Each run starts five minutes after the previous run finishes. Uploaders
continue writing to their existing Synology destinations.

The NAS read guard accepts an explicit `lookup-pilot` for rehearsal.
For cutover, create the NAS marker at `secrets/lxc-index/active` under
the AgentsView archive root so the ordinary `lookup` command uses the
LXC index. Transcript fetches still come from the NAS, including
Claude sidecars. To roll back, first
[start and verify the NAS standby](../../services/agentsview/README.md#starting-the-nas-standby-for-recovery).
Then remove the marker and restore the nginx upstream to
`192.168.7.211:18080`.

The live HTTPS route uses LXC 104 on iMac Pro at `192.168.7.58:8080`.
Synology keeps a stopped recovery instance. On beelink, the original site
configuration is retained at
`/opt/authelia-lite/data/agentsview-nginx-pre-ekn.conf`. Validate nginx
with `docker exec nginx nginx -t` before reloading either route. LXC 104
uses the original Synology bearer token so existing browser sign-ins
continue to work across cutover and rollback.

## Staging a schema-changing upgrade

Keep CT104 serving during the candidate's migration and index build. In the
0.53.0 restore rehearsal the candidate took about 31 minutes to start listening
and 90 minutes to provide authenticated full-text search.

Check available space in the Proxmox thin pool and on the physical iMac Pro.
A linked clone shares the checkpoint blocks, then consumes space as either
guest writes. Budget for that growth and the snapshots held for rollback.
During a coordinated checkpoint, let the mirror finish, stop the AgentsView
service, take a named snapshot of CT104, then start the original service.

Set `checkpoint` to the verified snapshot name and `staging_ctid` to an unused
CT ID. On `imac-pro-pve`, request the linked clone explicitly.

```sh
pct clone 104 "$staging_ctid" --full 0 --snapname "$checkpoint" \
  --hostname agentsview-upgrade-test
```

Check that Proxmox linked the root, `/data` and `/sources` volumes in the same
thin pool. The snapshot includes `/sources` even though the scheduled backup
excludes it. Before starting the clone, remove its copied network interfaces
and disable automatic startup, the original app unit, the mirror and ingestion
timers. Run the candidate with `--no-sync` and verify authenticated search on
loopback. Confirm both expected matches and an empty result for a known absent
term after indexing.

Compare the migrated database with the original checkpoint before replaying
new transcripts. Check session, message, and saved annotation parity, and run
SQLite `quick_check` on the migrated copy.

For a read-only comparison, mount the stopped checkpoint volumes read-only.
Bind-mount each database file read-only inside a separate writable scratch
directory. Copy each persisted `-wal` file to its corresponding scratch
directory. SQLite can then open both databases with `mode=ro` and create the
derived shared-memory files in scratch. Budget space for each full WAL file
plus the SQLite sidecars. Confirm that both schemas are readable before
starting the comparison. Retain the original checkpoint files untouched.

Keep the original guest and checkpoint available for rollback. Before changing
the live route or version pin, verify that the candidate can catch up to the
current transcript archive and serve the expected search results.

## Codex ingestion and capacity

CT104 serves the dashboard. The NAS container is an on-demand rollback index.
A successful Mac upload only confirms the first hop. The guest mirror publishes
new files first, then uses rsync --existing --append-verify for Codex rollouts
to retain inode identity and verify the prefix. A final ordinary rsync covers
rewrites and shorter files. All passes use the read-only NAS key, without
deletion. Keep the NAS mirror guard and guest unit in sync via mirror.yml.
For an existing installation use the ingestion tag to update just the guard,
mirror service and monitor. Let any active mirror finish before deployment.

The 300 GiB /sources volume needs room for a complete temporary copy of the
largest file during ordinary reconciliation. Check both guest free space and
the backing thin pool before extending it. On December 17 the old 150 GiB
volume repeatedly ran out of space while replacing a 9.68 GB rollout.
A failed rsync can remove its temporary file before df runs.

Every five minutes agentsview-ingestion.timer checks the previous 48 hours
of nonempty NAS rollout receipts against active SQLite paths, sizes and mtimes.
It uses NAS ctime as an approximation of receipt time because uploads preserve
mtime. Pending entries persist across runs, including appends to old sessions.
The check reads no transcript content. It fails after 15 minutes of lag, on
SSH or database errors, or below 30 GiB free or twice the largest recent file,
whichever is greater. Failures appear in systemd and the journal on CT104.
No outbound notification credentials are needed.

```sh
systemctl list-timers 'agentsview-*'
journalctl -u agentsview-ingestion -u agentsview-mirror --since '2 hours ago'
df -h /sources /data
systemctl start agentsview-ingestion.service
```

For missing mirror files, inspect rsync errors and storage first. For files
already on the guest, compare their stat data with the sessions table and
check /data/debug.log and authenticated GET /api/v1/sync/status. The check
does not exercise the search endpoint. Confirm search with a session-scoped
/api/v1/search/content request. An idle archive alone is not an error.
Avoid restarting the daemon or rebuilding the database to fix transfer lag.

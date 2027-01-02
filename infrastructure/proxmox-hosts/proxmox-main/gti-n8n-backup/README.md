# GTi n8n off-host backup

The rootful GTi stack at `/opt/n8n-ai-starter-kit` runs n8n 2.49.5 and
PostgreSQL 16.16 as of December 15, 2026. Proxmox pulls online PostgreSQL
custom-format dumps of `n8n` and `email_triage_shadow`, the PostgreSQL globals,
and a tar of the n8n bind mount, shared data, `.env`, Compose file and Dockerfile.
The tar covers both the environment and on-disk encryption configuration and
excludes the n8n event logs and crash journal. The database dumps are individually
consistent. The file tar and the two databases are captured in separate steps
while n8n is live. The running Qdrant had zero collections at verification time
and is outside this backup's scope.

The receiver writes to the existing root-owned, mode 0700 directory at
`/mnt/f39ac8b4-7319-42ec-b12e-dd3d4d98a85f/proxmox-backup-pilot/gti-n8n-offhost`.
It verifies every zstd stream and writes a SHA-256 manifest before atomically
publishing the generation. It keeps seven nightly generations and preserves
the December 7 manual recovery archive.

Before each scheduled pull, the receiver records available bytes and the
largest retained nightly generation's allocated size. It warns in the
backup journal if another generation of that size would leave less than
64 GiB of shared headroom or if it cannot make an estimate. This measurement
does not reserve disk space and does not defer the backup. Use
`sudo /usr/local/libexec/gti-n8n-backup capacity` to measure without a pull.
Archives contain the n8n encryption key, database credentials and private workflow
data. Keep the directory root-only and use privileged local tooling to inspect it.

## Install and verify before enabling the timers

1. On GTi, install `gti-n8n-backup-source` as root:root, mode 0755, at
   `/usr/local/libexec/gti-n8n-backup-source`. On proxmox-main, install the
   receiver and notifier as root:root, mode 0755, under `/usr/local/libexec`, and
   install the three service files and two timers under `/etc/systemd/system`
   as root:root, mode 0644.
2. On proxmox-main, create root-only `/etc/gti-n8n-backup` and generate a
   dedicated key with
   `ssh-keygen -t ed25519 -N '' -f /etc/gti-n8n-backup/id_ed25519`.
   Populate `/etc/gti-n8n-backup/known_hosts` using the GTi ED25519 host public
   key read through an already trusted GTi connection, with host
   `192.168.7.151` as the first field. Keep the key private on proxmox-main.
   Append the dedicated public key to GTi's root `authorized_keys` with these
   options before the key type. Preserve the existing entries.

   ```text
   from="192.168.7.139",restrict,command="/usr/local/libexec/gti-n8n-backup-source"
   ```

3. With the timers disabled, run `sudo /usr/local/libexec/gti-n8n-backup pull`
   and then `sudo /usr/local/libexec/gti-n8n-backup check` on proxmox-main.
   Running the executable directly keeps the verification separate from systemd
   notification routing. Check the new generation as root with
   `sha256sum -c SHA256SUMS` from inside its directory.
4. After rollout approval, run `systemctl daemon-reload` and then
   `systemctl enable --now gti-n8n-backup.timer gti-n8n-backup-freshness.timer`.
   The pull runs at 04:15 Proxmox local time. The freshness check runs at
   00:30, 06:30, 12:30 and 18:30 and fails if the latest generation is missing,
   incomplete or at least 28 hours old, or the destination disk is unavailable.
   Both units route failures through the existing Proxmox
   `homelab-backup-mirror` notification matchers. Inspect the backup and
   freshness service journals on proxmox-main.

For recovery, verify the manifest in private scratch, decompress the database
archives and inspect them with a matching PostgreSQL major version. Recover
cluster roles and both databases into an isolated PostgreSQL instance. Recover
the Compose and n8n data files with their original ownership and encryption
configuration. Keep the n8n scheduler disconnected during isolated recovery.

## Upgrading GTi n8n to PostgreSQL 18

GTi n8n uses PostgreSQL 16.16. The cutover candidate is the explicitly
pinned PostgreSQL 18.7 image used in the restore rehearsal:

```text
docker.io/library/postgres:18.7-trixie@sha256:07315615d76e42127d2030b527f049d8a0af49e64f2b6fe6fcde26f9ce4bf786
```

The Dec 28, 2026 nightly generation restored both databases on 16.16 and
18.7. Table row counts, ownership and grants to other roles matched. The
existing owner gained PostgreSQL's newer `MAINTAIN` privilege on two Gmail
triage tables. The n8n workflow, workflow history, credential and saved
execution payload checksums matched. The deployed n8n image started in a
disconnected test pod, denied unauthenticated workflow access and read all
57 workflows and 16 credentials using the restored encryption configuration.
The restored workflow triggers stayed disabled during the rehearsal.

### Before the maintenance window

- Prove the most recent scheduled off-host backup is complete. Verify all
  archive hashes, the pinned candidate image and space for both data
  directories on GTi. Confirm the backup timer and other GTi maintenance
  leave enough time for the migration and rollback.
- Rehearse the final Compose render and rollback with network authentication.
  The test used loopback and a disposable restore administrator. The live
  candidate must use the existing passwords, role membership and network
  authentication. Remove temporary restore roles or privileges before
  connecting the candidate to n8n.
- Use a new bind directory owned by the candidate image's PostgreSQL user.
  Mount it at `/var/lib/postgresql` and verify the restored data at
  `/var/lib/postgresql/18/docker`. Preserve the existing PostgreSQL 16
  directory and exact Compose and environment files.
- Identify the n8n service, incoming webhooks and any writers to either
  database. Arrange a short owner-supervised window with enough time to
  return to PostgreSQL 16 before accepting new writes.

### Cutover and rollback

1. Drain workflows and pause new webhook ingress and other writers. Stop n8n
   through the existing service controls. With the old database still
   running, confirm writers have drained and take final dumps of both
   databases and roles, plus the n8n file archive. Verify the final bundle
   before proceeding.
2. Restore the final bundle into the separate PostgreSQL 18 data directory.
   Verify database roles, health, and application credentials from the
   intended network. Compare the final workflow and saved execution coverage.
   Keep the PostgreSQL 16 directory untouched.
3. Point only the n8n stack at the accepted PostgreSQL 18 data. With incoming
   work still paused, verify n8n readiness, sign-in and Gmail triage access.
   Use the scheduled backup as the forward recovery check once the cutover
   is accepted. Leave the existing backup schedule in place.
4. If validation fails before new writes, stop the candidate and restore the
   original Compose, environment and PostgreSQL 16 data directory. Verify
   the same n8n health and access before reopening ingress. Once real writes
   have landed on PostgreSQL 18, preserve that database and reconcile the new
   writes before returning to PostgreSQL 16.

Publish the live Compose change only when the tested data directory and
migration window are ready. Merging a change under `services/nvidia-gpu/`
can start the Services deployment.

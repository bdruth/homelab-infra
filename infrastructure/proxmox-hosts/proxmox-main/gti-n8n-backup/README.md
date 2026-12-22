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

# Asrock Graylog off-host backup

Asrock publishes a paired MongoDB archive and OpenSearch snapshot at
04:35 America/Chicago. Proxmox Main can pull that pair and the complete
shared OpenSearch repository to its separate USB backup volume. The timer
runs at 05:15 after the ordinary local backups. The timer runs only at its ordinary scheduled time.

The source takes the same exclusive lock as the local publisher. Its
read-only rsync module exports the two backup trees through a restricted
SSH command. The receiver checks the same native receipt before and
after transfer, verifies the received Mongo archive and OpenSearch catalog,
and seals the received files before publishing a root-only generation.
Unchanged files are linked from the preceding generation after a checksum
comparison. A failure leaves earlier generations available.

## Install and verify

1. On Asrock, install `graylog-offhost-source` (mode `0755`),
   `graylog-offhost-rsyncd.conf` (mode `0644`) and the parent directory's
   `verify-checkpoint.py` (mode `0755`) in
   `/usr/local/libexec/homelab-graylog-backup/`, owned by root.
2. On Proxmox Main, verify that the existing USB backup volume is mounted
   with UUID `f39ac8b4-7319-42ec-b12e-dd3d4d98a85f`. Create
   `proxmox-backup-pilot/asrock-graylog-offhost` on that volume as
   root with mode `0700`. Install `graylog-offhost-backup` and the
   same `verify-checkpoint.py` in the receiver's matching libexec directory.
3. Create root-only `/etc/graylog-offhost` on Proxmox Main. Generate a
   dedicated Ed25519 key at `/etc/graylog-offhost/id_ed25519` and add the
   currently trusted Asrock host public key to
   `/etc/graylog-offhost/known_hosts` under the alias
   `asrock-graylog-source`. Add the dedicated public key to Asrock's
   root `authorized_keys` with this prefix. Preserve other entries.

   ```text
   from="192.168.7.139",restrict,command="/usr/local/libexec/homelab-graylog-backup/graylog-offhost-source"
   ```

4. In a quiet window with the timer disabled, run the receiver with
   `pull YYYY-MM-DD` for a verified local checkpoint and then
   `check YYYY-MM-DD` against the published copy. The receiver reserves
   64 GiB plus room for a full source copy and skips a start while the
   CT113 or n8n backup service or a Proxmox backup task is active.
   The transfer is limited to 24 MiB/s. Check the mount and resulting usage before enabling the timer.
5. Install the service and timer in `/etc/systemd/system/` on Proxmox
   Main, reload systemd, and enable the timer. Confirm the next scheduled
   run in local time. Verify its systemd result and run `check` for the
   published date. Review failed units and available capacity alongside
   the existing backup checks.

`check` reads the full SHA-256 manifest and revalidates the MongoDB and
OpenSearch pair. Perform a consuming restore against an isolated copy.
Treat published generations as read-only because unchanged files can
be shared between generations. The receiver retains every published
generation until a retention policy is agreed and tested.

[Restricted rsync documentation](https://download.samba.org/pub/rsync/rrsync.1)

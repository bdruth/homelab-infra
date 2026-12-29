# AppFlowy off-host backup

Proxmox Main pulls a private archive from Asrock at 05:45 America/Chicago.
The sender exports one read-only PostgreSQL snapshot for both the logical
database dump and the object references. It reads the referenced object
versions over the application's existing HTTPS endpoint. A version change
during capture or an unexpected absence fails the generation.

The receiver checks the backup disk UUID, the archive layout and every file
hash. It also verifies that each database reference has a matching payload.
Only a complete generation is published. The Proxmox
`homelab-backup-mirror` matcher reports a failed scheduled run. The job keeps
existing generations.

## Installation

1. On Asrock, install `appflowy-backup-source` and `capture.py` under
   `/usr/local/libexec/homelab-appflowy-backup` as root. Verify that the
   host Python can import `boto3` and that `zstd` is installed.
2. On Proxmox Main, install `receive.py` and `appflowy-backup-notify` under
   the same root-owned library directory. Verify that `zstd` and the
   existing Proxmox notification matcher are present. Install the two
   service units and the timer under `/etc/systemd/system` as mode 0644.
3. Use a separate key for this pull. Store the key, pinned Asrock host key,
   and SSH configuration in root-only `/etc/homelab-appflowy-backup` on
   Proxmox Main. The SSH alias `appflowy-backup-source` connects as root to
   Asrock, with `IdentitiesOnly yes`, the dedicated identity, and the
   pinned host key. Authorize that public key on Asrock with the receiver
   address and the forced command below. Keep existing authorizations.

   ```text
   from="192.168.7.139",restrict,command="/usr/local/libexec/homelab-appflowy-backup/appflowy-backup-source"
   ```

4. On both hosts, place the approved missing-document digest in root-only
   `/etc/homelab-appflowy-backup/approved-missing.sha256`. Derive it from
   the three confirmed disposable document IDs in the protected recovery
   record. Sort their exact S3 collab keys, join them with newline separators
   and a final newline, and save only the SHA-256 digest. The capture and
   receive checks both require the exact match. Keep the original document
   identities private.
5. Verify the source and receiver with the timer disabled. Confirm a
   published generation and an isolated restore before enabling the
   scheduled job. Observe the first ordinary scheduled backup and record
   the result in Beads.

## Restore

Keep the archive in private scratch. It contains AppFlowy's database,
attachment payloads, publication data, and offloaded document bodies.
Verify `SHA256SUMS`, restore the database to isolated PostgreSQL of the
same major version, and import each manifest entry at its exact object
key in an isolated bucket. Follow the existing AppFlowy
[restore checks](../README.md), using the strict offloaded-object report
to distinguish the three known disposable pages from other missing
objects. Verify sign-in, workspace folders, document bytes, attachments,
and the published page through the restored application.

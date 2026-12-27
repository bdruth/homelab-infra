# Asrock Graylog local retention

Keep the latest 21 verified local MongoDB and OpenSearch backup pairs and the
standalone recovery snapshot. Proxmox Main retains its off-host copies. The
06:15 America/Chicago timer follows the local 04:35 capture and the 05:15
off-host copy. A skipped or stale off-host copy prevents local expiry.

The receiver verifies the current off-host checkpoint through the existing
`graylog-offhost-backup check` entry point. The Asrock service then locks the
native Graylog publisher, checks the live repository against the verified
off-host snapshot names, UUIDs and MongoDB digests, and expires only the older
paired days. It uses the native snapshot deletion API so OpenSearch can
preserve files shared with retained snapshots.

## Install and verify

1. Install `graylog-local-retention.py` as root:root mode `0755` in
   `/usr/local/libexec/homelab-graylog-backup/` on Asrock and Proxmox Main.
   Use the current capture and off-host tooling in that same directory.
2. On Asrock, create a root-only `/etc/graylog-retention`. Generate a
   dedicated Ed25519 key at `/etc/graylog-retention/id_ed25519` and write
   the known Proxmox host public key to
   `/etc/graylog-retention/known_hosts` under `proxmox-graylog-retention`.
   Add the dedicated public key to Proxmox Main's host-local
   `/root/.ssh/authorized_keys2` with mode `0600` and the prefix below.
   Verify that sshd uses that file. The existing `authorized_keys` symlink
   points to cluster-wide keys.

   ```text
   from="192.168.7.175",restrict,command="/usr/bin/python3 -I /usr/local/libexec/homelab-graylog-backup/graylog-local-retention.py proof"
   ```

3. After verifying the first scheduled off-host copy, run
   `graylog-local-retention.py plan` on Asrock and check the eligible days.
   Install the service and timer. Write the first accepted scheduled
   checkpoint date (YYYY-MM-DD) into root-owned mode `0600`
   `/etc/graylog-retention/enabled-since`. Reload systemd and enable the timer.
   Check the next scheduled invocation and observe its terminal result.

The service reports elapsed expiry by checkpoint day. A failed operation can
leave an intact pair in `/srv/graylog-snapshots/.retention-pending` while the
snapshot outcome is checked. Same-day retries use the same off-host
generation. If a later proof does not cover a pending directory, check the
archived proof and the native snapshot before restoring or removing that directory.

[OpenSearch snapshot deletion](https://docs.opensearch.org/latest/api-reference/snapshots/delete-snapshot/)

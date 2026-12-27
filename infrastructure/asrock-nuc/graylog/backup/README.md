# Asrock Graylog backup recovery reference

The local backup timer runs at 04:35 America/Chicago. It publishes a Graylog
MongoDB archive and a matching OpenSearch snapshot each day under
`/srv/graylog-snapshots`. The dedicated ext4 mount keeps the repository
separate from the root filesystem. Preserve both `paired/` and
`repository/` together. OpenSearch snapshots share repository files, so
copy the repository as a whole from a consistent capture. See the
[OpenSearch snapshot documentation][snapshots].

See the [off-host backup procedure](offhost/README.md) for the independent copy.
The [local retention procedure](retention/README.md) uses that verified copy before expiry.

## Restore the backup tooling

Use the backup and monitor service and timer files in this directory as the
Asrock systemd reference. The installed units are root-owned with mode
`0644` under `/etc/systemd/system`. The Python programs run under
`/usr/local/libexec/homelab-graylog-backup`, owned by root with script mode
`0700`. The capture relies on Python with `cryptography`, Podman, the
running Graylog stack, and its registered `homelab_asrock` filesystem
repository.

Recover the publisher `capture.py` from the protected Asrock recovery
bundle `/var/backups/graylog-local-backup.qgd4zFta/`. The recorded copy and
the installed publisher both have SHA-256
`2541c449c429a94d08bb0796ea1b30c05b4b05b5f65649b9d630bf3e6d4cfe2a`.
Restore the existing root-only Graylog administrator credential separately
from the protected host recovery material. Run the publisher with
`--check` to verify the restored mount, credential, MongoDB tooling and
Graylog indexer health before enabling the existing timer.

Install the Telegraf fragment in `/etc/telegraf/telegraf.d/`. The monitor
refreshes its aggregate line protocol file roughly every five minutes. It
checks the latest MongoDB archive and its receipt and reports when the
backup is older than 28 hours or the snapshot filesystem falls below its
capacity thresholds.

The recorded mount UUID identifies the current Asrock snapshot volume.
Confirm the mount and the Data Node repository bind before restoring the
scheduler on replacement storage. Update the capture and monitor volume
checks together if the approved recovery target has a new UUID.

## Verify a paired checkpoint

Run from this directory as root. Use the local checkpoint date shown under
`paired/`.

```sh
sudo python3 verify-checkpoint.py 2026-12-24
sudo python3 verify-checkpoint.py 2026-12-24 --root /srv/recovered-graylog
```

The command verifies the private receipt and MongoDB archive checksum,
then checks the exact successful snapshot, index membership, and required
snapshot metadata in the selected OpenSearch repository. Run it once the
scheduled backup or retention operation has settled. A full restore
requires restoring the paired MongoDB archive and importing the snapshot
into an isolated OpenSearch and Graylog stack.

[snapshots]: https://docs.opensearch.org/docs/2.19/tuning-your-cluster/availability-and-recovery/snapshots/snapshot-restore/

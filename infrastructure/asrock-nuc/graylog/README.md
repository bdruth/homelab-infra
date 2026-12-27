# Asrock Graylog recovery reference

These files capture the rootful Podman configuration on `asrock-nuc` after the
Dec 13 shutdown fix in `homelab-infra-s1a.46.2`. Recreate containers only during
an approved recovery or maintenance window after verifying the data and snapshot
mounts.

- Restore the data, configuration, and custom plugin at the paths in
  `create-container.sh`. The Data Node snapshot repository is on a separate
  mounted filesystem at `/srv/graylog-snapshots`.
- Supply the existing `graylog.env` and `datanode.env` from the protected host
  backup as root-owned files with mode `0600`.
- The verified Dec 26 deployment bundle is in `deployment-2026-12-26` alongside
  the Proxmox Main off-host Graylog checkpoints. Check `DEPLOYMENT.SHA256SUMS`
  and extract the archive in root-only scratch. It includes the live
  OpenSearch configuration and keystores, the backup administrator
  credential, and the active units and drop-ins. Use the templates to render
  new container PID paths during reconstruction.
- Make the pinned images available locally. Data Node 7.2.3 uses the bundled
  OpenSearch 2.19.6 distribution at the path set in `create-container.sh`.
  The internal bridge is
  `graylog-asrock-isolated` (`10.89.7.0/24`, gateway `10.89.7.1`). The edge
  bridge is `graylog-asrock-edge` (`10.89.8.0/24` and
  `fddb:a840:9463:b361::/64`, gateways `10.89.8.1` and
  `fddb:a840:9463:b361::1`). Both have container DNS enabled.

Run `bash create-container.sh mongo`, then `node`, then `app` as root. Each
command creates one container under its final service name. Render the unit
templates in a private staging directory using the new containers’ actual
conmon PID-file paths.

```bash
stage=$(mktemp -d)
for part in mongo node app; do
  name="graylog-asrock-$part"
  unit="container-$name.service"
  pidfile=$(podman inspect --format '{{.ConmonPidFile}}' "$name")
  sed "s|@CONMON_PIDFILE@|$pidfile|g" "$unit.in" > "$stage/$unit"
done
systemd-analyze verify "$stage"/*.service
```

On the existing host, the `70-split-cgroup.conf` drop-ins hold `Delegate=yes`
and the current PID files. The node’s `60-lvm-shutdown-order.conf` orders the
snapshot storage service. The templates combine those effective settings with
the base units. When restoring the full templates, check for stale drop-ins
from earlier container IDs before enabling the units.

The `--cgroups=split` and `Delegate=yes` pairing keeps each workload in its
service cgroup. Systemd starts MongoDB, Data Node, then Graylog. Shutdown uses
the reverse service order, with the snapshot mount held through Data Node
stop. After a supervised boot, inspect the previous journal for ordered stop
events and exit status, confirm the mount and all three service cgroups, then
check Graylog readiness, current ingest, and a read from an older index.

See [the backup recovery reference](backup/README.md) for the local snapshot
volume, paired checkpoint verification, and backup health monitoring.

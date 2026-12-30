# YAMS VPN recovery on Ubuntu-22

`yams-bruth.service` starts the rootless Compose project in `/opt/yams`. The
project's Gluetun container owns the network namespace used by qBittorrent,
Bitmagnet, and Bitmagnet PostgreSQL. A systemd state of `active (exited)`
confirms that the detached Compose command completed. The VPN health reporter
checks the tunnel and the current process namespace of each dependent.

```bash
ssh -o BatchMode=yes ubuntu-22 /usr/local/libexec/homelab-yams-vpn-health.py --probe-only
```

A healthy result has `up=1`, `tunnel_healthy=1`, and `matched_members=3`.
The `homelab-yams-vpn-health.timer` reports those checks to the Grafana YAMS
VPN alert. On Dec 21, 2026 Gluetun exited with SIGSEGV. Podman recorded an
attempted restart with no subsequent successful start. The original cause
remains unknown. An isolated exercise reproduced the loss of connectivity
when the namespace owner exits and verified the ordered recovery below.

## Gluetun 3.41.4

The publisher's [stable release](https://github.com/passteque/gluetun/releases/tag/v3.41.4)
updates WireGuard route handling, firewall rule serialization, and DNS
initialization. The production profile uses Mullvad WireGuard and already
disables the removed surveillance blocklist. Verify the actual client DNS
and application paths after the upgrade.

| Role | Docker Hub Linux AMD64 image |
| --- | --- |
| Candidate | `docker.io/qmcgaw/gluetun:v3.41.4@sha256:cb39fca2160a0c19314345dd7fb820196513ff3a59ba75ee57c21716c65a09de` |
| Rollback | `docker.io/qmcgaw/gluetun:v3.41.3@sha256:1baa76576dea1dfbafbd62bb635daf40fd87171f63273c2fdfe630418783011e` |

## Recover the cohort

Run as the Compose owner on Ubuntu-22 with the rootless Podman socket. Confirm
the four container IDs and the other five YAMS services' generations.

```bash
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/podman/podman.sock"
```

Check the recordings and PostgreSQL
mounts, verify a recoverable PostgreSQL backup, and preserve the exact original
Compose file and private Gluetun config on the host. For an image upgrade,
cache both immutable images and verify that the rendered Compose candidate
changes only `services.gluetun.image`. Wait for idle qBittorrent transfers and
verify the existing Sonarr and Radarr connection before a planned interruption.

Use a positive stop timeout on Ubuntu-22. A networkless test on the installed
Podman 4.9.3 exited with code 137 when using `--time -1`. The same test stopped
cleanly with a positive timeout. Allow PostgreSQL its existing 75-second stop
budget and verify its exit code and shutdown log.

1. Stop `qbittorrent` and `bitmagnet` first. Stop `bitmagnet-postgres` and confirm
   a clean database shutdown, then stop `gluetun` if still running. Keep
   unrelated containers and the project's systemd unit running.
2. For an image replacement or stale container-to-container references, remove
   the four stopped containers one at a time in that order using the verified
   IDs. Podman can attempt to remove a namespace owner before its dependents
   when all IDs are passed in one invocation. Keep all volumes and bind
   directories. For an outage with the same verified Gluetun ID and intact
   container definitions, use the stopped containers for the ordered startup.
3. Apply the verified Compose file when changing image. Start Gluetun alone and
   wait for `/gluetun-entrypoint healthcheck` to pass inside it. A failed tunnel
   check keeps PostgreSQL and both app containers stopped. Keep the existing
   firewall and Watchtower exclusion.
4. Start PostgreSQL, verify `pg_isready` over TCP inside its namespace, then
   start Bitmagnet and qBittorrent. Check the current tunnel and all three
   actual namespace matches with the reporter. Verify PostgreSQL and
   Bitmagnet readiness, qBittorrent's queue and authenticated Sonarr and Radarr
   reads, and the next normal VPN monitor sample. Compare the five other YAMS
   generations with the preflight.

If PostgreSQL stops uncleanly, preserve its data and wait for WAL recovery
after the tunnel is healthy. Confirm that PostgreSQL accepts connections as
primary before starting Bitmagnet and qBittorrent.

For recreated containers, the normal startup command is
`docker compose up -d --no-deps --pull never SERVICE` from `/opt/yams`, using
`gluetun`, then `postgres`, then `bitmagnet` and `qbittorrent` only after their
readiness gates. For retained containers, use `podman start` in the same order
with the same gates.

If the candidate fails, repeat scoped shutdown in the same order, restore
private config and the sealed Compose file as needed, and bring up the old
image with the same readiness checks. Retain PostgreSQL data in place after a
clean shutdown. Use its recovery backup only if the data itself needs repair.

### Verify a Bitmagnet database restore

Run `check-bitmagnet-restore.sh` on an isolated recovery host with space for the
sealed archive and restored database. On Synology, wait for native backup jobs
to finish and storage activity to settle. Use a new root-owned Btrfs directory
created with `mktemp -d /volume1/@bitmagnet-restore.XXXXXXXX`.

Copy the archive and its `source.json`, `SEALED.json`, and `fingerprint.sql`
from verified custody into the private recovery directory. Set the directory
mode to 0700 and the file modes to 0600. From the recovery directory, run
`umask 077` and create the input manifest:

```sh
sha256sum source.json SEALED.json fingerprint.sql > RESTORE-INPUT.SHA256SUMS
```

Cache the verified PostgreSQL 16.16 image for the recovery host. The pin is
`docker.io/library/postgres@sha256:a21b89cba8b1d2fde2c32d6bf5b50d540ab370ac05e93dfc63ad36a8893341ae`.
Run the verifier with `podman`, `/usr/local/bin/docker`, or Synology's
`/var/packages/ContainerManager/target/usr/bin/docker`, the private recovery
directory, and one available CPU number. The verifier checks the archive and
the matching source and seal receipts before creating a networkless container
with one CPU, 2 GiB of RAM, and a fresh scratch data directory.

For a limited maintenance window, run the verifier under the NAS's GNU
`timeout --signal=TERM --kill-after=45s DURATION`. Choose a duration that
leaves time for the 45-second cleanup allowance before the next scheduled
backup. The timeout sends TERM first so the verifier can remove its restore
and checksum containers. Confirm both containers have exited before the next
backup starts.

Accept the restore only when `restore-attempt/acceptance.json` confirms the
source fingerprint, valid indexes, a clean shutdown, and a successful
PostgreSQL page checksum scan. Preserve the archive, receipts, and private
logs until the restore review is complete.

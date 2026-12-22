# Pihole Ansible Playbook

This Ansible playbook installs and configures Pi-hole on a remote host.

## Features

- Installs Pi-hole and necessary dependencies
- Configures Pi-hole with custom DNS records
- Sets up CNAME records for local hosts
- Backups configuration to S3 bucket
- Manages blocklists, allow/deny entries, groups and clients as repo state

## Upstream resolver chain

```text
client -> dnsdist (192.168.7.3) -> Pi-hole :53 -> unbound :5454 -> stubby :5453 (DoT) -> NextDNS
```

stubby does the encrypted hop to NextDNS but builds replies **without DNS name
compression**. An answer with many records (the Eufy API hosts, S3 and ELB names:
a CNAME plus 7-9 A records) grows from about 240 to over 700 bytes. Clients that
do not use EDNS are limited to 512 bytes over UDP, so stubby answered them with
`TC=1` and no records. Anything that does not retry over TCP, which includes many
IoT devices, never resolved those names. A new Eufy Indoor Cam E30 looped on
`security-app.eufylife.com` and failed setup with "failed to connect to the
network" until unbound was added in December 2026.

`dig` hides this because it silently retries truncated replies over TCP. To test,
use `dig +noedns +ignore` against the port you care about and look for `tc` in the
flags. `main.yml` runs that check against unbound on every deploy.

Do not point `upstreams` at stubby directly. If unbound is ever removed, the
same truncation comes back for those clients.

## Blocking configuration

Blocklists and allow/deny entries live in `vars/main.yml` and are reconciled into
`gravity.db` when the managed templates change, identically on blue and green.
Keep shared policy in `vars/main.yml` so both peers can rebuild from the repo.

| Variable | Purpose |
| --- | --- |
| `pihole_adlists` | Blocklist URLs |
| `pihole_domainlist` | Allow/deny entries (`type`: 0 exact allow, 1 exact deny, 2 regex allow, 3 regex deny) |
| `pihole_domainlist_absent` | Entries to retire, by `(domain, type)` |
| `pihole_groups` / `pihole_clients` | Per-client policy |
| `*_prune` | When true, anything absent from the corresponding var is deleted |

The prune flags default to false so an urgent fix made via the UI survives the next
deploy. The tradeoff is that superseded entries linger, so use
`pihole_domainlist_absent` to retire one deliberately.

Two templates apply this, split by cost: `gravity-config.sql.j2` (groups, clients,
domainlist) only needs `pihole reloadlists`, while `gravity-adlists.sql.j2` forces a
full `pihole -g` rebuild that re-downloads every list and takes minutes. Adding an
adlist row on its own blocks nothing until gravity runs.

## Recover policy on a rebuilt peer

The playbook downloads the Teleporter ZIP to
`/root/pi-hole-pihole-teleporter.zip`. Use a verified backup from the intended
generation. The scheduled backup also saves a root-only copy at
`/var/backups/pihole/teleporter-latest.zip` before it compares the object-store
backup. This copy is available during object-store outages.
The gravity-only archive restores groups, clients, rules, adlists,
and their associations while preserving the target peer's DNS settings,
credentials, and DHCP leases.

Verify that the other backend can resolve a private name and a public name
over UDP and TCP. Keep the rebuilt peer out of rotation during the import.
Run the following on the rebuilt peer as root from this playbook directory.
The CLI procedure was verified on FTL v6.9.

```sh
set -eu
work=$(mktemp -d /root/pihole-policy-recovery.XXXXXXXX)
python3 prepare-gravity-restore.py /root/pi-hole-pihole-teleporter.zip "$work/gravity-only.zip"
systemctl stop pihole-FTL
pihole-FTL sqlite3 /etc/pihole/gravity.db ".backup $work/gravity-before.db"
pihole-FTL --teleporter "$work/gravity-only.zip"
pihole-FTL sqlite3 -readonly /etc/pihole/gravity.db 'PRAGMA quick_check; PRAGMA foreign_key_check;'
```

Proceed only if the commands succeed and SQLite prints only `ok`. Verify the
expected rules and groups, then start FTL, verify its DNS answers, and return
the peer to rotation. If a check fails, keep the peer out of rotation and
restore the saved SQLite backup while FTL is stopped.

## Changes

- Updated the full pihole.toml template to the live FTL v6.8 schema on both nodes.
- The playbook compares parsed TOML values before replacing the live file, so
  FTL's regenerated comments and formatting do not cause a restart on every run.
- `--tags pihole-config` runs the same managed template tasks without the
  installer, package, blocklist, and backup tasks when only DNS config changes.
- CNAME records are now directly generated in the pihole.toml cnameRecords array
- Maintains all other Pi-hole configuration settings

## Moving Graylog

Keep the web URL `graylog.cusack-ruth.name` pointed at the reverse proxy.
The proxy, Scrypted, Fluent Bit, MicroK8s syslog, and dnsdist syslog use
`graylog-direct.cusack-ruth.name` for the backend. To move Graylog, verify the
new backend serves HTTP on 9000, GELF TCP on 12201, and syslog TCP and UDP on
5140. Repoint the single `graylog-direct`
CNAME in `vars/main.yml` and apply the record to both Pi-hole peers. Verify
both peers, the public web endpoint, and a fresh searchable record from each
sender. From the Nginx network, check the new backend over each IP family
advertised by the alias. Roll back by restoring the previous CNAME target on
both peers.

Keep the old listeners online until the new backend passes the checks above.
Nginx re-resolves the alias through its 60-second resolver cache. Fluent Bit
limits reuse of each TCP connection to four cycles. Scrypted and MicroK8s host
syslog reconnect periodically through rsyslog. Both dnsdist peers use queued
TCP forwarding and reconnect after forwarding batches. Allow for DNS caching
and the sender's forwarding cadence when checking the new backend.

Each DNS HA peer emits a local syslog heartbeat every five minutes through
its dnsdist forwarding rule. The Graylog sender monitor accepts either syslog
transport during a rollover. After a DNS cutover, confirm that the TCP input
received a new
`homelab-dnsdist-graylog-heartbeat-v1` message from each peer.

## Testing

To test the template generation locally:

```bash
cd ansible/pihole
docker-compose -f test-docker-compose.yml up
```

This will run a test that renders the pihole.toml.j2 template with the current DNS and CNAME records.

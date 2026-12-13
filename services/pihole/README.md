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
`gravity.db` on every deploy, identically on blue and green. Edit the vars, not the
web UI — the UI is fine for experimenting, but only what is in `vars/main.yml`
survives a rebuild and stays consistent across both hosts.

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

## Changes

- Updated the full pihole.toml template to the live FTL v6.8 schema on both nodes.
- The playbook compares parsed TOML values before replacing the live file, so
  FTL's regenerated comments and formatting do not cause a restart on every run.
- `--tags pihole-config` runs the same managed template tasks without the
  installer, package, blocklist, and backup tasks when only DNS config changes.
- CNAME records are now directly generated in the pihole.toml cnameRecords array
- Maintains all other Pi-hole configuration settings

## Testing

To test the template generation locally:

```bash
cd ansible/pihole
docker-compose -f test-docker-compose.yml up
```

This will run a test that renders the pihole.toml.j2 template with the current DNS and CNAME records.

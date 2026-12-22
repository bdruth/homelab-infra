# Tailnet DNS reconciliation

The systemd timer on `proxmox-main` checks the existing `cusack-ruth.name`
split-DNS route every five minutes. Either DNS guest can rejoin Tailscale with
a different IPv4 address after a rebuild. The reconciler applies a saved
OpenTofu plan only if the change updates the nameserver addresses in place and
both original MagicDNS peers pass private and public DNS tests over UDP and
TCP. A failed check leaves the route alone and the timer retries.

Install the pinned OpenTofu 1.13.11 binary at `/usr/local/bin/tofu`. Copy
`main.tf`, `.terraform.lock.hcl`, `reconcile.sh` and `check-route.py` from
`infrastructure/dns/dns-ha/tailnet/` to
`/usr/local/libexec/homelab-tailnet-dns/`. Install both unit files in
`/etc/systemd/system/`.

Place the dedicated Tailnet backend configuration in
`/etc/homelab-tailnet-dns/backend.tfbackend`. Use the state key
`homelab-infra/dns/tailscale-split-dns.tfstate`. Put the S3 credentials and a
Tailscale OAuth client in the root-owned mode `0600` file
`/etc/homelab-tailnet-dns/credentials`, with one assignment per line.

```text
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
TAILSCALE_OAUTH_CLIENT_ID=
TAILSCALE_OAUTH_CLIENT_SECRET=
```

The backend credential needs state and lock access. The OAuth client needs
Devices Core Read and DNS Write. The DNS route must already be imported into
the remote state before enabling the timer.

```sh
sudo systemctl daemon-reload
sudo systemctl start homelab-tailnet-dns.service
sudo journalctl -u homelab-tailnet-dns.service -n 30 --no-pager
sudo systemctl enable --now homelab-tailnet-dns.timer
```

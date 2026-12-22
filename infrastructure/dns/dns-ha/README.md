# DNS High Availability Configuration

## Configuration

Example `terraform.tfvars` file:

```hcl
gw_addr = "<gateway-ip-addr>"
dns_ip_addr = "<lxc-container-ip>"
ssh_priv_key_path = "<path-to-ssh-private-key>"
s3_backend_endpoint = "http://<your-url-to-alt-s3-api-endpoint>:9000"
s3_bucket_tf_state = "<your-bucket-name>"
proxmox_api_url = "https://<your-proxmox-api-url>:8006/api2/json"
pihole_blue_remote_state_key = "<unique-name-of-your-blue-pihole-state-file>.tfstate"
pihole_green_remote_state_key = "<unique-name-of-your-green-pihole-state-file>.tfstate"
```

## Tailnet DNS

The `tailnet/` OpenTofu root manages the existing `cusack-ruth.name` split
route separately from the Proxmox guests. It resolves the two MagicDNS device
names to IPv4 addresses. The credential needs read access to the core device
inventory and permission to manage DNS. Supply it through the provider's
`TAILSCALE_OAUTH_CLIENT_ID` and `TAILSCALE_OAUTH_CLIENT_SECRET` environment
variables. The node enrollment key is separate.

Configure `tailnet/config.s3.tfbackend` from its example. The homelab route
is already imported. For a new state backend, run the one-time import from
the `tailnet/` directory.

```sh
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly
tofu import tailscale_dns_split_nameservers.homelab cusack-ruth.name
tofu plan
```

The initial plan should show no route changes. OpenTofu 1.10 or later is
required for the S3 state lock.

The [Proxmox reconciler](../../proxmox-hosts/proxmox-main/tailnet-dns.md)
checks for resolver changes every five minutes, including after a rebuild
performed outside CI. It waits for both original MagicDNS names to be online
and verifies private and public lookups over TCP and UDP before applying an
in-place resolver address change. On `proxmox-main`, an operator can also
trigger a check and inspect the result directly.

```sh
sudo systemctl start homelab-tailnet-dns.service
sudo journalctl -u homelab-tailnet-dns.service -n 30 --no-pager
```

For read-only troubleshooting from another connected tailnet client, use the
same backend configuration and run the reconciler in plan-only mode.

```sh
bash reconcile.sh --plan-only
```

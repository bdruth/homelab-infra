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

Configure `tailnet/config.s3.tfbackend` from its example with a dedicated
state key. From the `tailnet/` directory, initialize and adopt the route once.

```sh
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly
tofu import tailscale_dns_split_nameservers.homelab cusack-ruth.name
tofu plan
```

The initial plan should show no route changes. After a DNS guest rebuild,
verify the replacement has joined the tailnet under its original MagicDNS name
and responds over TCP and UDP on port 53. From a connected tailnet client,
save the plan and compare its nameservers with the two online peers. The
checker also verifies the expected private record and a public lookup on
each planned nameserver.

```sh
set -o pipefail
work=$(mktemp -d)
tofu plan -out="$work/tailnet.plan"
tofu show -json "$work/tailnet.plan" | \
    python3 check-route.py grafana.cusack-ruth.name 192.168.7.198
```

Review and apply that saved plan if the route needs to change, then verify a
zone lookup through the client resolver. Keep the saved plan private and
remove the temporary directory after the window.

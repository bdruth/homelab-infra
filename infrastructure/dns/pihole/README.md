# Pihole DNS Configuration

## Configuration

Example `terraform.tfvars` file:

```hcl
gw_addr = "<gateway-ip-addr>"
ssh_priv_key_path = "<path-to-ssh-private-key>"
s3_backend_endpoint = "http://<your-url-to-alt-s3-api-endpoint>:9000"
s3_bucket_tf_state = "<your-bucket-name>"
proxmox_api_url = "https://<your-proxmox-api-url>:8006/api2/json"
```

The `blue.tfvars` and `green.tfvars` files are used to configure the blue and green environment details respectively. Specifically, the LXC IP addr assigned to each container is configured there.

Example:

```hcl
pihole_ip = "<lxc-container-ip>"
```

## Backup notification credentials

A push that changes only the supported Pushover fields in the encrypted Pi-hole
configuration uses the existing Pi-hole Blue backup job. A shared rotation may
include the corresponding Open WebUI watchdog and NUT fields. The DNS workflow
reads Blue's deployed address from state, verifies the installed Pi-hole release
and backup job, and updates the notification file without a release lookup.

For a manual credential-only deployment, set `DEPLOY_SSH_KEY_FILE` and run
`./pkgx-deploy.sh --pihole-backup-notification` from the repository root. Use
`--locked-collections` as a second argument to install the locked dependencies
if Ansible is not configured locally. A full deployment requires verified
stable Pi-hole release metadata. Check the GitHub rate limit before retrying
after HTTP 403 or 429.

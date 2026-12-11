# Infrastructure Directory

OpenTofu's Ansible provisioners check SSH host keys against
`.gitea/ssh_known_hosts`. For a new or rebuilt guest, read the ED25519 public
host key through the authenticated Proxmox console and record it under the guest
IP used by the provisioner. Verify the key before retrying provisioning.

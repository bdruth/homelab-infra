# AgentsView browser on VM 115

OpenTofu manages the existing Debian 13 VM on imac-pro-pve using its own S3
state at `homelab-infra/agentsview-browser.tfstate`. The guest starts on
host boot with 2 cores, 3 GiB RAM, a 20 GiB local qcow2 disk and DHCP on
vmbr0. The pinned MAC is `BC:24:11:76:63:58`. Its current lease is 192.168.7.84.

## Check or recover state

Run from the repository root with git-crypt unlocked and the usual homelab
S3 and Proxmox credentials exported. The pinned BPG provider accepts a
single token. This keeps the existing Proxmox credentials out of HCL and plans.

```sh
export PROXMOX_VE_API_TOKEN="${PM_API_TOKEN_ID:?}=${PM_API_TOKEN_SECRET:?}"
stack=infrastructure/agentsview-browser
tofu -chdir="$stack" init -backend-config=config.s3.tfbackend -lockfile=readonly
tofu -chdir="$stack" validate
tofu -chdir="$stack" plan -detailed-exitcode
```

Expect exit 0. The existing API token lacks `VM.Monitor` for optional guest
IP discovery, so a 403 warning for that operation is expected. Confirm DHCP and
the host public key via Proxmox. No additional permissions are required.

```sh
ssh -o BatchMode=yes root@192.168.7.229 'qm config 115; qm guest cmd 115 network-get-interfaces; qm guest exec 115 -- cat /etc/ssh/ssh_host_ed25519_key.pub'
```

If **only state is missing**, first confirm the backend and the guest identity.
The import block should show one import with zero additions, updates and
deletions. Adopt the existing guest and repeat the plan.

```sh
tofu -chdir="$stack" import proxmox_virtual_environment_vm.browser imac-pro-pve/115
tofu -chdir="$stack" plan -detailed-exitcode
```

## Recover the VM or cloud-init

The provider manages the cloud-init drive and its reference to the host-local
snippet. [create.sh](create.sh) owns the snippet contents and seeds the boot
disk from a checksum-pinned Debian image. The script takes an administrator's
SSH **public** key on stdin. The `local` datastore must allow images and snippets.

If **only the snippet is missing**, restore it from the original public key.
This mode checks the existing guest and refuses to overwrite a file. It does
not rerun cloud-init or rotate keys on a running guest.

```sh
ssh -o BatchMode=yes root@192.168.7.229 "RESTORE_SNIPPET_ONLY=1; $(cat infrastructure/agentsview-browser/create.sh)" < ~/.ssh/id_rsa.pub
```

If **the guest is lost**, ensure the old guest is offline and the VM ID and MAC
are free. OpenTofu blocks replacement and checks that the named guest exists.
Run the bootstrap once. It writes the snippet, imports the verified cloud
image, expands the disk and starts VM 115. If it fails, inspect `qm config 115`
before retrying. An allocated ID stops the script.

```sh
ssh -o BatchMode=yes root@192.168.7.229 "$(cat infrastructure/agentsview-browser/create.sh)" < ~/.ssh/id_rsa.pub
```

Wait for cloud-init and the QEMU agent. Verify the guest identity as above.
Recheck the existing state with a plan, or import if state is missing. Pin
the new SSH host key in [known_hosts](../../services/agentsview/browser/known_hosts)
and update the address there and in [collector inventory](../../services/agentsview/collectors.hosts.yml)
if DHCP changed. Use the [combined playbook](../../services/agentsview/collectors.yml)
to provision the guest and authorize its new restricted SSH keys on CT104.

```sh
ansible-playbook -i services/inventory.yml -i services/agentsview/collectors.hosts.yml services/agentsview/collectors.yml --tags browser,web
```

Match the installer version to CT104 and update Chrome for Testing's stable
release and SHA-256 together. Chrome for Testing does not update itself.
Debian security updates are separate.

## Session and recovery

Use the [VM's Proxmox console](https://proxmox.cusack-ruth.name/?console=kvm&novnc=1&vmid=115&node=imac-pro-pve&resize=scale)
to sign in to the intended personal ChatGPT and
Claude accounts. Anyone with console or host administrator access can use these
sessions. The VM exposes no web desktop or browser debugging port. The unprivileged
desktop user starts Chrome automatically and reopens it after exit. Browser sessions
survive a guest reboot. The SSH relay uses Chrome native messaging and the private
CT104 command. No second AgentsView archive runs here.

The first installation used Chrome for Testing 159.0.8154.112 and the
AgentsView 0.52.0 extension. After a controlled reboot, the private relay
reconnected, Cowork reported that it needed authentication, and Chrome ran
with its sandbox enabled. Check these conditions without displaying any chat data.

```sh
ssh -o BatchMode=yes root@192.168.7.84 'systemctl is-active lightdm agentsview-cowork-upload.timer; pgrep -u browser -cx chrome; ss -ntp dst 192.168.7.58:22; cat /var/lib/agentsview-cowork/status.json'
```

Browser sign-ins persist in this profile. Use only the intended
personal workspace. Switching to a team account can change what the ChatGPT
extension reads. Applying changes to the browser or collector through the playbook
restarts the desktop. Avoid updates during a login or an active sync.

The boot disk is excluded from scheduled Proxmox backups because it holds live logins
and SSH identities. Rebuild the guest from these files, authorize fresh keys and sign
in again if lost. Revoke old logins and keys when retiring or replacing the collector.
Archive recovery is separate. Unsynchronized changes depend on the providers retaining
their copies.

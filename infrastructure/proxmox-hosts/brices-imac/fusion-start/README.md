# Older iMac Proxmox VM startup

The login job starts the older iMac's Fusion 25H2 Proxmox guest after its Fusion
account signs into macOS. It waits up to two minutes for the external VMs volume,
checks its UUID, and uses the VM bundle already running on that volume. A copy
of the VM running from another location blocks startup. Fusion starts headless
once per login, so a later guest shutdown stays effective.

## Prepare the supervised restart

Complete the external OpenCore boot check in `homelab-infra-2nq`. Have the owner
enable automatic login for the Fusion account in **System Settings → Users &
Groups**. Run the following from this directory as the Fusion account during
the supervised window.

```sh
helper="$HOME/Library/Application Support/Homelab/fusion-proxmox-start"
agent="$HOME/Library/LaunchAgents/name.cusack-ruth.homelab.fusion-proxmox.plist"

mkdir -p "$(dirname "$helper")" "$(dirname "$agent")"
test ! -e "$helper" && test ! -e "$agent" &&
  install -m 0700 fusion-proxmox-start "$helper" &&
  "$helper" --check &&
  plutil -lint name.cusack-ruth.homelab.fusion-proxmox.plist &&
  install -m 0644 name.cusack-ruth.homelab.fusion-proxmox.plist "$agent"
```

After the coordinated restart, confirm macOS starts from the external SSD and the
Fusion account signs in automatically. Check the login job and running VM.

```sh
launchctl print "gui/$(id -u)/name.cusack-ruth.homelab.fusion-proxmox"
"/Applications/VMware Fusion.app/Contents/Library/vmrun" -T fusion list
```

The job exit status should be zero. Confirm the external Proxmox VM appears in
the list without a bridged-network authorization prompt, Proxmox has all three
votes, and the hosted guests and DNS are reachable. Record the result in
`homelab-infra-ufu`.

## Recover the VM's network from the Fusion console

A running VM can still have a disconnected network adapter. If Proxmox is
unreachable after login, open the older iMac's running VM in Fusion and check
the guest link from its console.

```sh
ip -br link show ens33
ip -br addr show vmbr0
bridge link show dev ens33
```

On Dec 30, `vmbr0` kept the management address while `ens33` showed
`NO-CARRIER`. Reconnecting the existing adapter and cycling the guest
interface did not restore carrier on the custom `vmnet2` network.

If the console shows the same carrier loss and the older iMac's USB Ethernet
link is active, keep the VM running. In the VM's **Network Adapter** settings,
select **Bridged Networking → USB 10/100/1G/2.5G LAN** for the existing
adapter. This recovered the guest on the same LAN with its original MAC and
management address.

Repeat the console checks. Expect `LOWER_UP` on `ens33` and a forwarding
bridge port on `vmbr0`. Verify management access from another LAN host,
three Proxmox quorum votes, Home DNS, and the media apps. If carrier remains
down, keep the console open and check the USB adapter and switch link before
attempting a reboot.

## Disable the login job

Wait for the startup helper to finish and confirm the VM is running. In the
Fusion account, unload the job and save the disabled plist.

```sh
target="gui/$(id -u)/name.cusack-ruth.homelab.fusion-proxmox"
agent="$HOME/Library/LaunchAgents/name.cusack-ruth.homelab.fusion-proxmox.plist"

if launchctl print "$target" >/dev/null 2>&1; then
    launchctl bootout "$target"
fi
if ! launchctl print "$target" >/dev/null 2>&1 && test ! -e "$agent.disabled"; then
    mv -f "$agent" "$agent.disabled"
fi
```

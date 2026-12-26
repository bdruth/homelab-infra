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

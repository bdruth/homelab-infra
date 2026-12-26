# DNS handoff recovery

Use the recovery guard during a watched Keepalived handoff between CT113 and
CT114. Run each timer on the Proxmox node that hosts its guest so the timer
survives a guest reboot. The guard requires the expected node and guest
identity, active DNSDist, Tailscale and D-Bus, and the expected CNAME over
IPv4 and IPv6 with UDP and TCP. It then starts Keepalived if inactive.
The timer and guard are temporary parts of the operator's maintenance window.

Copy the checked source to a private root-owned directory on the hosting node
and verify its checksum. Set `guard` to the absolute path on that node.
Before stopping a peer's Keepalived service, verify both DNS paths from an
independent LAN host and arm the timer for the peer being stopped. Use a unique
unit name for the handoff.

```sh
guest=113
unit=homelab-keepalived-recovery-113
sudo /usr/bin/python3 -I "$guard" "$guest"
sudo systemd-run --unit="$unit" --on-active=5min --timer-property=AccuracySec=1s \
  --property=Type=oneshot --property=TimeoutStartSec=150s \
  /usr/bin/python3 -I "$guard" "$guest" --recover
sudo systemctl is-active "$unit.timer"
```

Confirm that both peers serve DNS, both Keepalived services are active, and
only the intended peer owns the VIPs before stopping the timer and service.
If the timer fired, read its journal to confirm that the guest passed readiness
and that Keepalived is active.

```sh
sudo journalctl -u "$unit.service" --no-pager
sudo systemctl stop "$unit.timer" "$unit.service"
```

A completed transient unit may already be unloaded. Check its load state
with `systemctl show -p LoadState` if the stop command reports that the unit
is missing.

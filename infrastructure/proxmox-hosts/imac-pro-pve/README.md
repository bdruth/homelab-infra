# imac-pro-pve host files

Reference copies of files installed by hand on the Proxmox node `imac-pro-pve`
(192.168.7.229). They are not applied by CI. Reinstall after a rebuild with:

```sh
install -m 0755 dns-standby-backup agentsview-backup /usr/local/sbin/
install -m 0644 *.service *.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dns-standby-backup.timer agentsview-backup.timer
```

| Unit | Schedule | Backs up | Destination on proxmox-main |
| --- | --- | --- | --- |
| `dns-standby-backup` | 02:15 daily | CT103 `pihole-green`, CT114 `dns-ha-2` (suspend mode) | `proxmox-backup-pilot/dns-standby-nightly`, keep 7 |
| `agentsview-backup` | 02:45 daily | CT104 `agentsview-pilot` (snapshot mode, about 15 GB) | `proxmox-backup-pilot/agentsview-nightly`, keep 7 |

Both scripts stream `vzdump --stdout` over SSH to the spare disk on proxmox-main
(UUID f39ac8b4-7319-42ec-b12e-dd3d4d98a85f), so nothing is written to this node's
disk. They refuse to run when that disk is not mounted, run `zstd -t` on the
received file before keeping it, and vzdump failures notify through the Proxmox
notification system. A failure of the later remote verification step does not
notify.

Before sending CT104's archive, the sender compares destination free space against
the shared 64 GiB reserve plus the largest retained CT104 archive. It logs a
warning in the backup service journal if the estimate crosses the reserve.
The estimate does not account for archive growth or concurrent writes. The
warning preserves the scheduled backup and its retention policy. Run
`agentsview-backup --capacity-only` to check the estimate without starting a
backup.

History: homelab-infra-ar5 (DNS standby move), homelab-infra-vlf (CT104).

## Kernel crash evidence

The iMac Pro can send kernel messages over the LAN to the older iMac Proxmox
host. The older host stores the messages in a separate persistent journal with
a 32 MiB limit and 14-day retention. Netconsole can capture a kernel panic while
the guest and its Ethernet driver can still transmit. A VMware stop that
prevents transmission can still leave the remote journal without an error.

Verify the older iMac address and Ethernet MAC against the current neighbor on
iMac Pro `vmbr0` before installing. Run the commands from
`infrastructure/proxmox-hosts`. Install the receiver first on the older host:

```sh
install -m 0644 brices-imac/homelab-imac-pro-netconsole-receiver.service /etc/systemd/system/
install -D -m 0644 brices-imac/journald-imac-pro-kernel.conf /etc/systemd/journald@imac-pro-kernel.conf.d/retention.conf
systemctl daemon-reload
systemctl enable --now homelab-imac-pro-netconsole-receiver.service
```

Install and start the sender on iMac Pro:

```sh
install -m 0644 imac-pro-pve/homelab-netconsole.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now homelab-netconsole.service
printf '<2>homelab iMac Pro netconsole receipt check\n' > /dev/kmsg
```

On the older iMac, verify the new marker with
`journalctl --namespace=imac-pro-kernel -u homelab-imac-pro-netconsole-receiver.service`.
If the check fails, disable and stop the sender unit on iMac Pro and the
receiver on the older iMac. The remote journal is retained for investigation.
Do not induce a panic on either host. The same kernel, e1000 driver, bridge
layout, and controlled panic were tested in a diskless, isolated guest.

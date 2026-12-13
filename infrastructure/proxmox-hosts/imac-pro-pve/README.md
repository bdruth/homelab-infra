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

History: homelab-infra-ar5 (DNS standby move), homelab-infra-vlf (CT104).

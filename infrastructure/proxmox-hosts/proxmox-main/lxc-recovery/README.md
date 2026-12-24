# Wakapi and Matterbridge LXC restores

The Wakapi and Matterbridge backups include a separate `mp0` disk for the application directory. Proxmox creates the mount directory during restore, so check its ownership after boot even when the archive has the correct owners. A restrictive shell umask can also prevent the restored application user from traversing `/opt`.

## Restore to an isolated guest

On a Proxmox node with enough free space on `local`, select a verified archive and an unused container ID. Use the default directory permissions for Proxmox's restore process. Keep capture files private separately if you record the run.

```bash
(
    umask 022
    pct restore "$restored_ctid" "$archive" --storage local --start 0 --onboot 0 --unique 1
)
```

Use `pct config "$restored_ctid"` before booting. Remove the inherited `netN` entries and any `hookscript` with `pct set "$restored_ctid" --delete "$key"`. Verify that the guest is unprivileged, has no device passthrough or custom LXC settings, and uses its own distinct `local` raw disks for `rootfs` and `mp0`. The expected `mp0` path is `/opt/wakapi` or `/opt/matterbridge`. Boot the disconnected guest with `pct start "$restored_ctid"`.

## Check and repair directory metadata

Run the helper from the Proxmox host. Set `app` to `wakapi` or `matterbridge`.

```bash
./pve-lxc-app-mounts check "$restored_ctid" "$app"
```

If the check reports a restore permission mismatch, repair the directory entries and rerun the check.

```bash
./pve-lxc-app-mounts repair "$restored_ctid" "$app"
./pve-lxc-app-mounts check "$restored_ctid" "$app"
```

Both directories should have mode `0755`. The guest root owns `/opt`, and the service's local user and primary group own the application mount directory. The helper checks the running guest's mount and systemd service configuration. Repair requires a guest with only its loopback interface and automatic start disabled. Ownership and permissions are applied to the two directory entries only.

If the service failed during the first boot, clear its failed state and restart it inside the isolated guest. Use the loopback endpoint to verify the application is serving requests.

| Application | Loopback endpoint |
| --- | --- |
| Wakapi | `http://127.0.0.1:3000/api/health` |
| Matterbridge | `http://127.0.0.1:8283/` |

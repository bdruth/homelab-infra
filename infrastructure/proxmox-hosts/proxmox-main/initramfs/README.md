# Proxmox Main boot drivers

Install `homelab-proxmox-main` as `/usr/share/initramfs-tools/modules.d/homelab-proxmox-main` on the Proxmox Main Mac mini.
Debian's initramfs-tools reads the drop-in on every build. The list preserves the console, internal NVMe, both Ethernet
adapters, and USB recovery storage drivers when the host's compact initramfs configuration selects dependencies.

## Install and verify

Check that the destination is absent or already has the same content. From this directory, install the file as root.

```sh
install -D -o root -g root -m 0644 homelab-proxmox-main /usr/share/initramfs-tools/modules.d/homelab-proxmox-main
```

Installation takes effect on future rebuilds. Before replacing a boot image, build a scratch image for the intended kernel.

```sh
scratch=$(mktemp -d)
mkinitramfs -o "$scratch/initrd.img" "$(uname -r)"
lsinitramfs "$scratch/initrd.img"
```

Check for `tg3`, `aqc111`, `uas`, `usb-storage`, `nvme`, and the current root storage and console support. Repeat
for the selected fallback kernel before replacing its image. Preserve a verified boot image before each replacement.
To roll back the drop-in, remove only the installed file. Use the saved boot image if rollback also requires restoring an
image generated with the drop-in.

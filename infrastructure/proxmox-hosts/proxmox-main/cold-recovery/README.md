# Proxmox cold capture

Use the staged UEFI rescue media during an approved console window to capture the offline system disk onto the
independent backup disk. The rescue image contains the exact [capture helper](pve-main-cold-capture) and
[disk inventory helper](pve-rescue-status) in this directory. Retrieve the media and its manifests from the protected
recovery evidence in `homelab-infra-cpt`.

The staged file is `proxmox-main-cold-capture.img.gz`. Its compressed SHA-256 is
`b3592d81c21f5b8376e1d21d472d3285aecd5b795a2b8deebedade7df246da26`. Its expanded SHA-256 is
`950d1a30ffe0835b3e598567db0f19991a5a3129f68eacb3b01097339a8c7eb7`. Verify both before preparing the
designated removable medium. Keep the original checksummed image and the independent backup disk available
throughout the maintenance window.

## Capture

1. Confirm the other cluster members can maintain quorum and serve DNS. Record the host, guest, DNS, and UPS
   baseline and confirm the guests can be shut down in order.
2. Boot the verified rescue media from the local console. Confirm that firmware accepts the medium under its
   current policy. On an Intel Mac, hold Option at startup to open Startup Manager.
   [Apple Startup Manager][startup], [Apple external boot policy][boot-policy].
3. Wait for the rescue shell and inspect the disks.

   ```sh
   pve-rescue-status /etc/pve-main-rescue.conf
   pve-main-cold-capture --check
   ```

   Require exactly one `system-nvme` and one `backup-partition`, on separate physical disks. The private rescue
   profile identifies the source by GPT UUID and full byte size, and the ext4 target by filesystem UUID. Check
   that both are unmounted and the system disk has no active swap or device holders. If either identification
   fails, return to inventory before attempting a capture.
4. Run `pve-main-cold-capture --capture` and follow the console confirmation. The helper rechecks the profiles,
   marks the source read-only, checks capacity for the full image plus reserve, and verifies the mounted
   destination before writing. It publishes `proxmox-main.raw`, `SHA256SUMS`, and `receipt.txt` together
   after a direct readback, then unmounts the backup volume.

## Recovery acceptance

From a private verifier, mount the backup volume read-only. Verify `sha256sum -c SHA256SUMS` from the published
directory and confirm the image size matches the source size in the capture receipt.

Attach the verified actual image read-only in a network-isolated UEFI VM with 4096-byte NVMe logical sectors.
Verify GPT and ESP visibility, GRUB and initramfs startup, and access to the root and var volumes. Use a separate
disposable writable overlay for any boot steps that need writes. Keep the VM disconnected from the production
cluster, including Corosync, and retain the original image and receipt independently of the maintenance host.

The isolated rehearsal used the tested rescue kernel and matching device geometry with synthetic disks. Native
firmware boot, capture and consuming verification of the actual host image are required before the major upgrade.

[startup]: https://support.apple.com/guide/security/boot-modes-sec7703b1423/web
[boot-policy]: https://support.apple.com/en-us/102522

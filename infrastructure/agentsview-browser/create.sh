#!/bin/bash
# Run on imac-pro-pve with a single public SSH key on stdin.
set -euo pipefail
[[ $(hostname -s) = imac-pro-pve ]] || exit 1
snippet=/var/lib/vz/snippets/av-browser-115.yaml
case "${RESTORE_SNIPPET_ONLY:-0}" in
    0) pvesh get /cluster/nextid --vmid 115 >/dev/null || exit 1 ;;
    1)
        [[ ! -e $snippet ]] || exit 1
        config=$(qm config 115) || exit 1
        grep -Fxq 'name: agentsview-browser' <<< "$config" || exit 1
        grep -Fxq 'cicustom: user=local:snippets/av-browser-115.yaml' <<< "$config" || exit 1
        ;;
    *) exit 2 ;;
esac
read -r algorithm key _
case "$algorithm" in ssh-rsa|ssh-ed25519) ;; *) exit 2 ;; esac
[[ $key =~ ^[A-Za-z0-9+/]+=*$ ]] || exit 2
ssh-keygen -lf /dev/stdin <<< "$algorithm $key" >/dev/null
mkdir -p /var/lib/vz/snippets
temp=$(mktemp "$snippet.XXXXXXXX")
trap 'rm -f "$temp"' EXIT
cat > "$temp" <<CLOUD
#cloud-config
hostname: agentsview-browser
manage_etc_hosts: true
disable_root: false
ssh_pwauth: false
users:
  - name: root
    lock_passwd: true
    ssh_authorized_keys:
      - $algorithm $key
packages:
  - qemu-guest-agent
runcmd:
  - [systemctl, start, qemu-guest-agent]
CLOUD
mv -f "$temp" "$snippet"
if [[ ${RESTORE_SNIPPET_ONLY:-0} = 1 ]]; then
    exit 0
fi
image=/var/lib/vz/template/av-debian13.qcow2
checksum=9f1a8c1fbca490070086a4c815400a9e6da6815aabe14cc855f295177feb51b4d24eb88beeafcd8979231f7b0571b03cea264aa4a1c4eb8e18fcbcf8fb953c96
if [[ ! -e $image ]]; then
    curl -fsSL --retry 3 https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-amd64.qcow2 -o "$image.part"
    echo "$checksum  $image.part" | sha512sum -c -
    mv -f "$image.part" "$image"
fi
echo "$checksum  $image" | sha512sum -c -
qm create 115 --name agentsview-browser --memory 3072 --cores 2 --cpu host --ostype l26 \
    --net0 virtio=BC:24:11:76:63:58,bridge=vmbr0 --scsihw virtio-scsi-single --agent enabled=1 \
    --serial0 socket --vga std --ide2 local:cloudinit --ipconfig0 ip=dhcp \
    --cicustom user=local:snippets/av-browser-115.yaml --onboot 1
qm set 115 --scsi0 "local:0,import-from=$image,format=qcow2,discard=on,backup=0,iothread=1" --boot order=scsi0
qm resize 115 scsi0 20G
qm start 115

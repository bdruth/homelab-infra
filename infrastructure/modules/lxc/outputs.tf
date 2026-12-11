output "lxc_ip_addr" {
  value = var.lxc_ip_addr == null ? null : split("/", proxmox_lxc.container.network[0].ip)[0]
}

output "lxc_id" {
  value = proxmox_lxc.container.id
}

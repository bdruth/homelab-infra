module "pihole" {
  source                 = "../../modules/pihole"
  pihole_suffix          = var.namespace
  ip_addr                = var.pihole_ip
  gw_addr                = var.gw_addr
  ssh_public_keys        = var.ssh_public_keys
  ssh_priv_key_path      = var.ssh_priv_key_path
  install_backup_crontab = var.install_backup_crontab
  target_node            = var.pihole_target_node
  storage_pool           = var.pihole_storage_pool
  os_template            = "synology1:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"
}

output "pihole_ip" {
  value = module.pihole.pihole_ip
}

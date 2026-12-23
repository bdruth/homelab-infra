module "wakapi_lxc" {
  source           = "../modules/lxc"
  lxc_target_node  = "proxmox-main"
  lxc_storage_pool = "local"
  lxc_os_template  = "synology1:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"
  lxc_hostname     = "wakapi"
  lxc_ip_addr      = var.wakapi_ip_addr
  lxc_gw_addr      = var.gw_addr
  lxc_memory       = "2048"
  lxc_onboot       = true
  ssh_public_keys  = var.ssh_public_keys
  lxc_mountpoints = [
    {
      mp      = "/opt/wakapi"
      size    = "10G"
      slot    = "0"
      key     = "0"
      storage = "local"
      backup  = true
    }
  ]
  lxc_nameserver = "192.168.7.3"
}

output "wakapi_ip" {
  value = module.wakapi_lxc.lxc_ip_addr
}

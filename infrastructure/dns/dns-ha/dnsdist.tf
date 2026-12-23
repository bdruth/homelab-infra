## The HA pair: dns-ha-1 (.12) and dns-ha-2 (.13).
##
## These are built alongside the original single node (dns-ha, .3) rather than
## by renumbering it. Nothing about the live container is mutated, and the pair
## can be proven healthy before anything is retired. Phase 2 stops dns-ha and
## hands .3 to keepalived as a unicast VRRP VIP floating across this pair, so
## .3 remains the LAN's DNS address permanently and eero never has to change.
##
## Separate module blocks rather than for_each: keying them would make each
## node's address depend on map ordering, and a future key change would destroy
## and recreate a live resolver. Ten duplicated lines is the cheaper trade.
##
## Each node points its boot-window resolver at a different Pi-hole so the pair
## has no common dependency before dnsdist binds :53.
module "dns_ha_lxc_1" {
  source           = "../../modules/lxc"
  lxc_hostname     = "dns-ha-1"
  lxc_target_node  = "proxmox-main"
  lxc_storage_pool = "local"
  lxc_os_template  = local.lxc_os_template
  lxc_ip_addr      = var.dns_ip_addr_1
  lxc_gw_addr      = var.gw_addr
  lxc_memory       = "512"
  lxc_swap         = "0"
  lxc_onboot       = true
  lxc_hwaddr       = "BC:24:11:27:F6:83"
  lxc_nameserver   = "127.0.0.1 192.168.7.2"
  ## ssh_public_keys is ForceNew -- changing it destroys and recreates the
  ## container. Treat edits to this value as a rolling rebuild of the pair, one
  ## node at a time, never both in a single apply.
  ssh_public_keys = var.ssh_public_keys
}

module "dns_ha_lxc_2" {
  source           = "../../modules/lxc"
  lxc_hostname     = "dns-ha-2"
  lxc_target_node  = "imac-pro-pve"
  lxc_storage_pool = "synology1"
  lxc_os_template  = local.lxc_os_template
  lxc_ip_addr      = var.dns_ip_addr_2
  lxc_gw_addr      = var.gw_addr
  lxc_memory       = "512"
  lxc_swap         = "0"
  lxc_onboot       = true
  lxc_hwaddr       = "BC:24:11:27:F6:82"
  lxc_nameserver   = "127.0.0.1 192.168.7.4"
  ssh_public_keys  = var.ssh_public_keys
}

locals {
  lxc_os_template = "synology1:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"

  ## Node 1 takes the VIP at priority 150, node 2 backs it up at 100. Both run
  ## keepalived in BACKUP state with nopreempt, so whichever node holds the VIP
  ## keeps it until it actually fails -- see keepalived.conf.j2. The health check carries
  ## weight -60, so an unhealthy master drops to 90 and a healthy backup (100)
  ## takes over -- but if both are unhealthy the master sits at 90 against the
  ## backup's 40 and keeps the VIP, rather than leaving nothing listening.
  vrrp_node_1 = jsonencode({
    keepalived_enabled = true
    vrrp_priority      = 150
    vrrp_unicast_src   = var.dns_ip_addr_1
    vrrp_unicast_peer  = var.dns_ip_addr_2
    vrrp_vip           = var.dns_vip_addr
    vrrp_vip6          = var.dns_vip6_addr
  })

  vrrp_node_2 = jsonencode({
    keepalived_enabled = true
    vrrp_priority      = 100
    vrrp_unicast_src   = var.dns_ip_addr_2
    vrrp_unicast_peer  = var.dns_ip_addr_1
    vrrp_vip           = var.dns_vip_addr
    vrrp_vip6          = var.dns_vip6_addr
  })

  dns_ip_addrs = [
    data.terraform_remote_state.pihole_blue.outputs.pihole_ip,
    data.terraform_remote_state.pihole_green.outputs.pihole_ip
  ]

  dnsdist_arguments = [
    "../../../services/dnsdist/main.yml",
    "-e", jsonencode({ dns_ip_addrs = local.dns_ip_addrs }),
  ]
}

moved {
  from = null_resource.install_dnsdist_1
  to   = module.install_dnsdist_1.null_resource.playbook
}

module "install_dnsdist_1" {
  source               = "../../modules/ansible-provision"
  host                 = module.dns_ha_lxc_1.lxc_ip_addr
  ssh_private_key_path = var.ssh_priv_key_path
  working_directory    = path.module
  ansible_arguments = concat(
    local.dnsdist_arguments,
    [
      "-e", local.vrrp_node_1,
      "-e", "dnsdist_graylog_tcp_forwarding=true",
      "-e", "ansible_python_interpreter=/usr/bin/python3",
    ],
  )

  triggers = {
    ansible_changes  = sha1(join("", [for f in sort(fileset("${path.module}/../../../services/dnsdist", "**")) : filesha1("${path.module}/../../../services/dnsdist/${f}")]))
    container_change = module.dns_ha_lxc_1.lxc_id
    dns_ip_addrs     = jsonencode(local.dns_ip_addrs)
    vrrp             = local.vrrp_node_1
  }
}

moved {
  from = null_resource.install_dnsdist_2
  to   = module.install_dnsdist_2.null_resource.playbook
}

module "install_dnsdist_2" {
  source               = "../../modules/ansible-provision"
  host                 = module.dns_ha_lxc_2.lxc_ip_addr
  ssh_private_key_path = var.ssh_priv_key_path
  working_directory    = path.module
  ansible_arguments = concat(
    local.dnsdist_arguments,
    [
      "-e", local.vrrp_node_2,
      "-e", "dnsdist_graylog_tcp_forwarding=true",
      "-e", "ansible_python_interpreter=/usr/bin/python3",
    ],
  )

  ## Serialized behind node 1. Terraform runs provisioners in parallel by
  ## default, and concurrent ansible-playbook invocations race on the shared
  ## pkgx venv (observed: "No such file or directory:
  ## /root/.pkgx/ansible.com/v2.21.2/venv/bin/python").
  ##
  ## Serializing the playbooks also lets the other resolver serve during rollout.
  depends_on = [module.install_dnsdist_1]

  triggers = {
    ansible_changes  = sha1(join("", [for f in sort(fileset("${path.module}/../../../services/dnsdist", "**")) : filesha1("${path.module}/../../../services/dnsdist/${f}")]))
    container_change = module.dns_ha_lxc_2.lxc_id
    dns_ip_addrs     = jsonencode(local.dns_ip_addrs)
    vrrp             = local.vrrp_node_2
  }
}

## The address clients actually use. Exposed so deploy.sh can gate on the VIP
## itself resolving, not merely on the two nodes being individually healthy --
## a VIP nobody holds would otherwise pass a per-node check unnoticed.
output "dns_vip" {
  value = var.dns_vip_addr
}

output "dns_vip6" {
  value = var.dns_vip6_addr
}

output "dns_ha_1_ip" {
  value = module.dns_ha_lxc_1.lxc_ip_addr
}

output "dns_ha_2_ip" {
  value = module.dns_ha_lxc_2.lxc_ip_addr
}

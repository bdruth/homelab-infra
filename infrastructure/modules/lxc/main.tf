terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    random = {
      source  = "hashicorp/random"
      version = ">= 3.7.2"
    }
    proxmox = {
      source  = "telmate/proxmox"
      version = "3.0.2-rc10"
    }
  }
}

resource "random_password" "root_password" {
  length           = 16
  special          = true
  override_special = "!#$%&*()-_=+[]{}<>:?"
}

resource "proxmox_lxc" "container" {
  features {
    nesting = var.lxc_nesting
  }
  cores    = var.lxc_cores
  hostname = var.lxc_hostname
  memory   = var.lxc_memory
  swap     = var.lxc_swap

  network {
    name   = "eth0"
    bridge = "vmbr0"
    ip     = var.lxc_ip_addr == null ? "dhcp" : "${var.lxc_ip_addr}/24"
    gw     = var.lxc_ip_addr == null ? null : var.lxc_gw_addr
    ip6    = "auto"
    hwaddr = var.lxc_hwaddr
  }

  nameserver = var.lxc_nameserver != null ? var.lxc_nameserver : null
  rootfs {
    acl       = false
    quota     = false
    replicate = false
    ro        = false
    shared    = false
    storage   = var.lxc_storage_pool
    size      = var.lxc_rootfs_size
  }

  ostemplate      = "synology1:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"
  password        = random_password.root_password.result
  ssh_public_keys = var.ssh_public_keys
  start           = true
  onboot          = var.lxc_onboot
  pool            = "terraform-prov-pool"
  target_node     = var.lxc_target_node
  unprivileged    = true

  dynamic "mountpoint" {
    for_each = var.lxc_mountpoints
    content {
      mp        = mountpoint.value.mp
      size      = mountpoint.value.size
      slot      = mountpoint.value.slot
      key       = mountpoint.value.key
      storage   = mountpoint.value.storage
      backup    = try(mountpoint.value.backup, null)
      volume    = try(mountpoint.value.volume, null)
      acl       = try(mountpoint.value.acl, null)
      quota     = try(mountpoint.value.quota, null)
      replicate = try(mountpoint.value.replicate, null)
      shared    = try(mountpoint.value.shared, null)
    }
  }
}

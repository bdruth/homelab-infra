terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    proxmox = {
      source  = "telmate/proxmox"
      version = "3.0.2-rc10"
    }
    random = {
      source  = "hashicorp/random"
      version = "3.9.1"
    }
  }

  backend "s3" {
    region                      = "main"
    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    use_path_style              = true
  }
}

provider "proxmox" {
  pm_api_url      = "https://proxmox.cusack-ruth.name/api2/json"
  pm_tls_insecure = false

  # Keep the upstream permission check without requiring Pool.Audit for this stack.
  pm_minimum_permission_list = [
    "Datastore.AllocateSpace",
    "Datastore.Audit",
    "Pool.Allocate",
    "Sys.Audit",
    "Sys.Console",
    "Sys.Modify",
    "VM.Allocate",
    "VM.Audit",
    "VM.Clone",
    "VM.Config.CDROM",
    "VM.Config.Cloudinit",
    "VM.Config.CPU",
    "VM.Config.Disk",
    "VM.Config.HWType",
    "VM.Config.Memory",
    "VM.Config.Network",
    "VM.Config.Options",
    "VM.Migrate",
    "VM.PowerMgmt",
  ]
}

variable "ssh_public_keys" {
  description = "Public keys for staging guest administration"
  type        = string
}

module "agentsview_pilot" {
  source = "../modules/lxc"

  lxc_hostname     = "agentsview-pilot"
  lxc_target_node  = "imac-pro-pve"
  lxc_storage_pool = "imac-pro-lvm"
  lxc_os_template  = "synology1:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"
  lxc_rootfs_size  = "16G"
  lxc_cores        = 6
  lxc_memory       = "16384"
  lxc_nesting      = false
  lxc_ip_addr      = null
  lxc_gw_addr      = null
  lxc_onboot       = true
  ssh_public_keys  = var.ssh_public_keys

  lxc_mountpoints = [
    {
      mp        = "/data"
      size      = "120G"
      slot      = "0"
      key       = "0"
      storage   = "imac-pro-lvm"
      backup    = true
      replicate = false
    },
    {
      mp        = "/sources"
      size      = "300G"
      slot      = "1"
      key       = "1"
      storage   = "imac-pro-lvm"
      backup    = false
      replicate = false
    }
  ]
}

output "container_id" {
  value = module.agentsview_pilot.lxc_id
}

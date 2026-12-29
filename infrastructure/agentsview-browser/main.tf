terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.127.0"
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
  endpoint = "https://proxmox.cusack-ruth.name/"
  insecure = false
}

# Refuse to provision an empty system disk on a missing guest. create.sh
# must seed Debian first, even if the backend still has the old VM's state.
data "proxmox_virtual_environment_vms" "browser" {
  node_name = "imac-pro-pve"
  filter {
    name   = "name"
    values = ["agentsview-browser"]
  }
}

import {
  to = proxmox_virtual_environment_vm.browser
  id = "imac-pro-pve/115"
}

resource "proxmox_virtual_environment_vm" "browser" {
  node_name     = "imac-pro-pve"
  vm_id         = 115
  name          = "agentsview-browser"
  started       = true
  on_boot       = true
  boot_order    = ["scsi0"]
  scsi_hardware = "virtio-scsi-single"

  agent {
    enabled = true
  }

  operating_system {
    type = "l26"
  }

  cpu {
    type  = "host"
    cores = 2
  }

  memory {
    dedicated = 3072
  }

  disk {
    interface    = "scsi0"
    datastore_id = "local"
    file_format  = "qcow2"
    size         = 20
    discard      = "on"
    iothread     = true
    # Keep signed-in Chrome profiles out of scheduled backups.
    backup = false
  }

  initialization {
    interface         = "ide2"
    datastore_id      = "local"
    file_format       = "qcow2"
    user_data_file_id = "local:snippets/av-browser-115.yaml"
    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }
  }

  network_device {
    model       = "virtio"
    bridge      = "vmbr0"
    mac_address = "BC:24:11:76:63:58"
  }

  serial_device {
    device = "socket"
  }

  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = contains(data.proxmox_virtual_environment_vms.browser.vms[*].vm_id, 115)
      error_message = "Verify VM 115 on imac-pro-pve. Recover a lost VM with create.sh before managing it with OpenTofu."
    }
  }
}

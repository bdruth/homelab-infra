terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    tailscale = {
      source  = "tailscale/tailscale"
      version = "0.30.0"
    }
  }

  backend "s3" {
    region                      = "main"
    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    use_path_style              = true
    use_lockfile                = true
  }
}

provider "tailscale" {
  tailnet = var.tailnet
}

variable "tailnet" {
  description = "Tailnet name, or - to select the tailnet for the API credential."
  type        = string
  default     = "-"
}

variable "magic_dns_suffix" {
  description = "MagicDNS suffix used to look up the two fully qualified device names."
  type        = string
  default     = "tail1caece.ts.net"
}

data "tailscale_device" "dns_ha_1" {
  name     = "dns-ha-1.${var.magic_dns_suffix}"
  wait_for = "60s"
}

data "tailscale_device" "dns_ha_2" {
  name     = "dns-ha-2.${var.magic_dns_suffix}"
  wait_for = "60s"
}

locals {
  peers = [data.tailscale_device.dns_ha_1, data.tailscale_device.dns_ha_2]
  peer_ipv4 = [
    for device in local.peers : [
      for address in device.addresses : address if can(cidrnetmask("${address}/32"))
    ]
  ]
}

resource "tailscale_dns_split_nameservers" "homelab" {
  domain      = "cusack-ruth.name"
  nameservers = toset(flatten(local.peer_ipv4))

  lifecycle {
    prevent_destroy = true

    precondition {
      condition = alltrue([
        for index, device in local.peers :
        device.authorized && !device.blocks_incoming_connections && length(local.peer_ipv4[index]) == 1
      ]) && length(toset(flatten(local.peer_ipv4))) == 2
      error_message = "The split DNS route needs two distinct authorized peers, each with one IPv4 address and inbound connections allowed."
    }
  }
}

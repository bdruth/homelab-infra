variable "pihole_suffix" {
  description = "pihole hostname (prefixed with 'pihole') [REQUIRED]"
  type        = string
}

variable "ip_addr" {
  description = "pihole ip address"
  type        = string
}

variable "gw_addr" {
  description = "pihole gateway address"
  type        = string
}

variable "target_node" {
  description = "Proxmox node for the Pi-hole container"
  type        = string
  nullable    = false
}

variable "storage_pool" {
  description = "Proxmox storage for the Pi-hole container's root disk"
  type        = string
  nullable    = false
}

variable "os_template" {
  description = "Proxmox volume ID for the Pi-hole container OS template"
  type        = string
  nullable    = false
}

variable "ssh_public_keys" {
  description = "SSH public key(s) to install in LXC"
  type        = string
}

variable "ssh_priv_key_path" {
  description = "path to SSH private key"
  type        = string
}

variable "install_backup_crontab" {
  description = "Install backup crontab"
  default     = false
  type        = bool
}

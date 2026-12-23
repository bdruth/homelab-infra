variable "lxc_ip_addr" {
  description = "Static IPv4 address, or null to use DHCP"
  type        = string
}

variable "lxc_gw_addr" {
  description = "container gateway address"
  type        = string
}

variable "lxc_hwaddr" {
  description = "container hardware (MAC) address"
  type        = string
  default     = null
}

variable "lxc_hostname" {
  description = "container hostname"
  type        = string
}

variable "lxc_target_node" {
  description = "Proxmox node hosting the container"
  type        = string
  nullable    = false
}

variable "lxc_cores" {
  description = "CPU cores available to the container"
  type        = number
  default     = null
}

variable "lxc_nesting" {
  description = "Enable nested container features"
  type        = bool
  default     = true
}

variable "lxc_memory" {
  description = "container memory in MB"
  type        = string
  default     = null
}

variable "lxc_swap" {
  description = "container swap in MB"
  type        = string
  # Defaults to "0" to match the provider's own schema default (Default: 0 in
  # resource_lxc.go -- the provider docs claiming 512 are wrong). Declaring it
  # explicitly matters: resourceLxcUpdate pushes swap on every in-place update
  # whether or not it changed, so an unrelated apply would otherwise silently
  # drive swap to the default. Callers needing swap set it explicitly.
  default = "0"
}

variable "ssh_public_keys" {
  description = "SSH public key(s) to install in LXC"
  type        = string
  nullable    = false
}

variable "lxc_storage_pool" {
  description = "LXC storage pool to use for containers"
  type        = string
  nullable    = false
}

variable "lxc_os_template" {
  description = "Proxmox volume ID for the container OS template"
  type        = string
  nullable    = false
}

variable "lxc_onboot" {
  description = "LXC containers starts on boot of proxmox, true or false"
  type        = bool
  default     = false
}

variable "lxc_rootfs_size" {
  description = "Size of the rootfs in GB for LXC containers. Default is 4GB."
  type        = string
  default     = "4G"
}

variable "lxc_mountpoints" {
  description = "Optional additional LXC mount points (mp0..mpN)."
  type = list(object({
    mp        = string,
    size      = string,
    slot      = string, # e.g. "0" for mp0
    key       = string, # usually same as slot
    storage   = string, # storage name for storage-backed, or host path for bind mount
    backup    = optional(bool),
    volume    = optional(string),
    acl       = optional(bool),
    quota     = optional(bool),
    replicate = optional(bool),
    shared    = optional(bool)
  }))
  default = []
}
variable "lxc_nameserver" {
  description = "Optional: Space-separated list of DNS servers for the LXC container. If null, the container will inherit DNS from the Proxmox host."
  type        = string
  default     = null # This makes the parameter optional
}

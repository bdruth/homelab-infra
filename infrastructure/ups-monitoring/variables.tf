variable "gw_addr" {
  description = "network gateway address"
  type        = string
}

variable "ups_monitoring_ip_addr" {
  description = "IP address for the ups-monitoring container"
  type        = string
}

variable "s3_backend_endpoint" {
  description = "endpoint URL to alternative s3 backend"
  type        = string
}

variable "s3_bucket_tf_state" {
  description = "bucket for IaC state"
  type        = string
}

variable "proxmox_api_url" {
  description = "API URL to manage proxmox LXC resources"
  type        = string
}

terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.28.0"
    }
    null = {
      source  = "hashicorp/null"
      version = "3.2.4"
    }
    random = {
      source  = "hashicorp/random"
      version = "3.8.0"
    }
    proxmox = {
      source  = "telmate/proxmox"
      version = "3.0.2-rc10"
    }
  }
  backend "s3" {
    region                      = "main" # Region validation will be skipped
    skip_credentials_validation = true   # Skip AWS related checks and validations
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    use_path_style              = true # Enable path-style S3 URLs (https://<HOST>/<BUCKET> https://developer.hashicorp.com/terraform/language/settings/backends/s3#use_path_style
  }
}


provider "proxmox" {
  # Configuration options
  pm_tls_insecure = false
  pm_api_url      = var.proxmox_api_url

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

provider "aws" {
  region                      = "main"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true
  skip_region_validation      = true
  endpoints {
    s3 = var.s3_backend_endpoint
  }
}

locals {
  remote_state_config_defaults = {
    region                      = "main"
    skip_credentials_validation = true
    skip_metadata_api_check     = true
    skip_requesting_account_id  = true
    use_path_style              = true
    skip_region_validation      = true
    endpoints = {
      s3 = var.s3_backend_endpoint
    }
  }
}

data "terraform_remote_state" "pihole_blue" {
  backend = "s3"

  config = merge(local.remote_state_config_defaults, {
    bucket = var.s3_bucket_tf_state
    key    = var.pihole_blue_remote_state_key
  })
}

data "terraform_remote_state" "pihole_green" {
  backend = "s3"

  config = merge(local.remote_state_config_defaults, {
    bucket = var.s3_bucket_tf_state
    key    = var.pihole_green_remote_state_key
  })
}

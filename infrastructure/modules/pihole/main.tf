terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    http = {
      source  = "hashicorp/http"
      version = ">= 3.5.0"
    }
  }
}

module "pihole_lxc" {
  source           = "../lxc"
  lxc_hostname     = "pihole-${var.pihole_suffix}"
  lxc_ip_addr      = var.ip_addr
  lxc_gw_addr      = var.gw_addr
  lxc_target_node  = var.target_node
  lxc_storage_pool = var.storage_pool
  lxc_os_template  = var.os_template
  ssh_public_keys  = var.ssh_public_keys
  lxc_onboot       = true
  lxc_rootfs_size  = "8G"
  lxc_memory       = "1024"
  lxc_nameserver   = "1.1.1.1"
}

data "http" "pihole_latest_release" {
  url                = "https://api.github.com/repos/pi-hole/pi-hole/releases/latest"
  request_timeout_ms = 10000

  lifecycle {
    postcondition {
      condition = self.status_code == 200 && try(
        can(regex("^v[0-9]+\\.[0-9]+(\\.[0-9]+)?$", jsondecode(self.response_body).tag_name)) &&
        tostring(jsondecode(self.response_body).name) == jsondecode(self.response_body).name &&
        trimspace(jsondecode(self.response_body).name) != "" &&
        jsondecode(self.response_body).draft == false &&
        jsondecode(self.response_body).prerelease == false,
        false,
      )
      error_message = "GitHub returned HTTP ${self.status_code} or invalid stable Pi-hole release metadata. Check the GitHub rate limit or release response before retrying a full deployment."
    }
  }
}

locals {
  pihole_latest_release     = try(jsondecode(data.http.pihole_latest_release.response_body).name, null)
  install_backup_extra_vars = "{\"install_backup_crontab\": true}"
  install_backup            = var.install_backup_crontab ? "-e '${local.install_backup_extra_vars}'" : ""
  install_backup_arguments  = var.install_backup_crontab ? ["-e", local.install_backup_extra_vars] : []
  ansible_python_arguments  = ["-e", "ansible_python_interpreter=/usr/bin/python3"]
}

moved {
  from = null_resource.run_ansible_playbook
  to   = module.install_pihole.null_resource.playbook
}

module "install_pihole" {
  source               = "../ansible-provision"
  host                 = module.pihole_lxc.lxc_ip_addr
  ssh_private_key_path = var.ssh_priv_key_path
  working_directory    = path.module
  ansible_arguments = concat(
    local.ansible_python_arguments,
    local.install_backup_arguments,
    ["../../../services/pihole/main.yml"],
  )

  # No trigger on the S3 teleporter backup: blue's backup cron re-uploads it
  # every 15 minutes, so its ETag changed on every deploy and re-provisioned
  # both nodes each time, while the playbook's restore step is disabled anyway.
  triggers = {
    pihole_version   = local.pihole_latest_release
    container_change = module.pihole_lxc.lxc_id
    ansible_changes  = sha1(join("", [for f in sort(fileset("${path.module}/../../../services/pihole", "**")) : filesha1("${path.module}/../../../services/pihole/${f}")]))
    install_backup   = local.install_backup
  }
}

moved {
  from = null_resource.run_ansible_maintenance_tag
  to   = module.maintain_pihole.null_resource.playbook
}

module "maintain_pihole" {
  source               = "../ansible-provision"
  host                 = module.pihole_lxc.lxc_ip_addr
  ssh_private_key_path = var.ssh_priv_key_path
  working_directory    = path.module
  ansible_arguments = concat(
    local.install_backup_arguments,
    local.ansible_python_arguments,
    ["../../../services/pihole/main.yml", "--tags", "maintenance"],
  )

  depends_on = [module.install_pihole]
}

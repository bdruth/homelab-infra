terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    http = {
      source  = "hashicorp/http"
      version = ">= 3.5.0"
    }
    null = {
      source  = "hashicorp/null"
      version = ">= 3.2.4"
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

  retry {
    attempts     = 3
    min_delay_ms = 2000
    max_delay_ms = 5000
  }
}

locals {
  pihole_latest_release = jsondecode(data.http.pihole_latest_release.response_body).name
  install_backup        = var.install_backup_crontab ? "-e '{\"install_backup_crontab\": true}'" : ""
}

resource "null_resource" "run_ansible_playbook" {
  # No trigger on the S3 teleporter backup: blue's backup cron re-uploads it
  # every 15 minutes, so its ETag changed on every deploy and re-provisioned
  # both nodes each time, while the playbook's restore step is disabled anyway.
  triggers = {
    pihole_version   = local.pihole_latest_release
    container_change = module.pihole_lxc.lxc_id
    ansible_changes  = sha1(join("", [for f in sort(fileset("${path.module}/../../../services/pihole", "**")) : filesha1("${path.module}/../../../services/pihole/${f}")]))
    install_backup   = local.install_backup
  }

  provisioner "local-exec" {
    command     = "until nc -zv ${module.pihole_lxc.lxc_ip_addr} 22; do echo 'Waiting for SSH to be available...'; sleep 5; done"
    working_dir = path.module
  }
  provisioner "local-exec" {
    command     = "bash ../../ansible-provision.sh '${var.ssh_priv_key_path}' -i '${module.pihole_lxc.lxc_ip_addr},' -u root -e 'ansible_python_interpreter=/usr/bin/python3' ${local.install_backup} ../../../services/pihole/main.yml"
    working_dir = path.module
  }
}

resource "null_resource" "run_ansible_maintenance_tag" {
  # triggers = {
  #   always_run = "${timestamp()}"
  # }
  depends_on = [null_resource.run_ansible_playbook]

  provisioner "local-exec" {
    command     = "until nc -zv ${module.pihole_lxc.lxc_ip_addr} 22; do echo 'Waiting for SSH to be available...'; sleep 5; done"
    working_dir = path.module
  }
  provisioner "local-exec" {
    command     = "bash ../../ansible-provision.sh '${var.ssh_priv_key_path}' -i '${module.pihole_lxc.lxc_ip_addr},' -u root ${local.install_backup} -e 'ansible_python_interpreter=/usr/bin/python3' ../../../services/pihole/main.yml --tags maintenance"
    working_dir = path.module
  }
}

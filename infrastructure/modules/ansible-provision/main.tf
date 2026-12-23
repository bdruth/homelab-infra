terraform {
  required_version = ">= 1.9.1, < 2.0.0"

  required_providers {
    null = {
      source  = "hashicorp/null"
      version = ">= 3.2.4"
    }
  }
}

locals {
  arguments = concat(
    [var.ssh_private_key_path, "-i", "${var.host},", "-u", "root"],
    var.ansible_arguments,
  )
  # Quote each argument separately so paths and JSON extra vars reach Ansible intact.
  shell_arguments = join(" ", [for argument in local.arguments : "'${replace(argument, "'", "'\"'\"'")}'"])
}

resource "null_resource" "playbook" {
  triggers = var.triggers

  provisioner "local-exec" {
    command     = "until nc -zv \"$ANSIBLE_HOST\" 22; do echo 'Waiting for SSH to be available...'; sleep 5; done"
    working_dir = var.working_directory
    environment = { ANSIBLE_HOST = var.host }
  }

  provisioner "local-exec" {
    command     = "bash \"$ANSIBLE_PROVISION_SCRIPT\" ${local.shell_arguments}"
    working_dir = var.working_directory
    environment = { ANSIBLE_PROVISION_SCRIPT = abspath("${path.module}/../../ansible-provision.sh") }
  }
}

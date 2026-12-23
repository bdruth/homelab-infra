variable "host" {
  description = "SSH host for the Ansible playbook"
  type        = string
  nullable    = false
}

variable "ssh_private_key_path" {
  description = "Path passed to the deployment SSH wrapper when CI has no temporary deployment key"
  type        = string
  nullable    = false
}

variable "working_directory" {
  description = "Directory from which to run the playbook"
  type        = string
  nullable    = false
}

variable "ansible_arguments" {
  description = "Playbook path and additional ansible-playbook arguments"
  type        = list(string)
  nullable    = false
}

variable "triggers" {
  description = "Values that should cause the playbook to run again after creation"
  type        = map(string)
  default     = null
}

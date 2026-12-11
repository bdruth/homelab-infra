#!/bin/bash
set -euo pipefail

configured_key=$1
shift
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
known_hosts="$script_dir/../.gitea/ssh_known_hosts"
if [[ ! -s "$known_hosts" ]]; then
  echo "The infrastructure SSH host key file is missing or empty." >&2
  exit 1
fi

known_hosts=${known_hosts//\\/\\\\}
known_hosts=${known_hosts//\"/\\\"}
printf -v known_hosts_arg '%q' "UserKnownHostsFile=\"$known_hosts\""
export ANSIBLE_HOST_KEY_CHECKING=True
export ANSIBLE_SSH_ARGS="-o StrictHostKeyChecking=yes -o $known_hosts_arg -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no -o ControlMaster=no -o ControlPath=none"
exec ansible-playbook "$@" --private-key "${DEPLOY_SSH_KEY_FILE:-$configured_key}"

#!/bin/bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ansible_version=$(ansible --version)
printf '%s\n' "$ansible_version"

# The pkgx Ansible bottle uses its own Python, which may differ from python on PATH.
ansible_python=$(sed -n 's/^[[:space:]]*python version = .* (\(.*\))$/\1/p' <<< "$ansible_version")
if [[ ! -x "$ansible_python" ]]; then
  echo 'Could not determine the Ansible controller Python executable.' >&2
  exit 1
fi

if [[ $# != 1 || $1 != --python-only ]]; then
  ansible-galaxy collection install -r "$script_dir/requirements.yml"
fi
exec "$ansible_python" -m pip install --disable-pip-version-check --require-hashes \
  --only-binary=:all: -r "$script_dir/ansible-python-requirements.txt"

#!/bin/bash

toolchain=(pkgx pkgx@1 +opentofu.org@1.13.14 +python@3.13 +pip +ansible)
if [[ $# == 1 && $1 == --check-toolchain ]]; then
  exec "${toolchain[@]}" bash -ec '
    tofu version
    exec ./setup-ansible.sh --python-only
  '
fi

# pkgx supplies its controller Python path. Keep Ansible's remote discovery
# unless the caller explicitly configured an interpreter before pkgx ran.
remote_python=(env -u ANSIBLE_PYTHON_INTERPRETER)
if [[ ${ANSIBLE_PYTHON_INTERPRETER+x} ]]; then
  remote_python=(env "ANSIBLE_PYTHON_INTERPRETER=$ANSIBLE_PYTHON_INTERPRETER")
fi
exec "${toolchain[@]}" "${remote_python[@]}" ./deploy.sh "$@"

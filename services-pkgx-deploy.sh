#!/bin/bash

toolchain=(pkgx pkgx@1.6.0 +ansible.com@2.22.1 +openssh.com@10.6.0 +python.org@3.15.3)

if [[ $# == 1 && $1 == --verify-collections ]]; then
  exec "${toolchain[@]}" bash -ec '
    pkgx --version
    ansible --version
    python --version
    ssh -V
    exec ./.gitea/install-ansible-collections.sh
  '
fi

exec "${toolchain[@]}" ./services-deploy.sh "$@"

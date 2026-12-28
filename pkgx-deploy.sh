#!/bin/bash

toolchain=(pkgx pkgx@1 +opentofu.org@1.13.13 +python@3.13 +pip +ansible)
if [[ $# == 1 && $1 == --check-toolchain ]]; then
  exec "${toolchain[@]}" bash -ec '
    tofu version
    exec ./setup-ansible.sh --python-only
  '
fi

exec "${toolchain[@]}" ./deploy.sh "$@"

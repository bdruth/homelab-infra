#!/bin/bash

toolchain=(pkgx pkgx@1 +opentofu.org@1.13.13 +python@3.13 +pip +ansible)
if [[ $# == 1 && $1 == --check-toolchain ]]; then
  exec "${toolchain[@]}" tofu version
fi

exec "${toolchain[@]}" ./deploy.sh "$@"

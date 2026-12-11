#!/bin/bash

pkgx pkgx@1 +opentofu.org@1.13.11 +python@3.13 +pip +ansible ./deploy.sh "$@"

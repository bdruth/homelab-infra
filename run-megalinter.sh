#!/bin/sh
set -eu

image=$1
platform=$2
shift 2

# The runner otherwise pulls even an explicit digest that Docker already has.
case "$image" in
  *@sha256:*)
    if cached_platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image" 2>/dev/null) &&
      [ "$cached_platform" = "$platform" ]; then
      set -- --nodockerpull "$@"
    fi
    ;;
esac

exec mega-linter-runner --platform "$platform" -d "$image" "$@"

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

# An unlocked checkout may point its Git filters at a host-only executable.
# Use the container's git-crypt for that standard filter without editing .git/config.
host_git_crypt=$(command -v git-crypt || :)
if [ -n "$host_git_crypt" ] &&
  [ "$(git config --local --get filter.git-crypt.clean 2>/dev/null)" = "\"$host_git_crypt\" clean" ] &&
  [ "$(git config --local --get filter.git-crypt.smudge 2>/dev/null)" = "\"$host_git_crypt\" smudge" ]; then
  set -- \
    --env GIT_CONFIG_COUNT=2 \
    --env GIT_CONFIG_KEY_0=filter.git-crypt.clean \
    --env 'GIT_CONFIG_VALUE_0=git-crypt clean' \
    --env GIT_CONFIG_KEY_1=filter.git-crypt.smudge \
    --env 'GIT_CONFIG_VALUE_1=git-crypt smudge' \
    "$@"
fi

exec mega-linter-runner --platform "$platform" -d "$image" "$@"

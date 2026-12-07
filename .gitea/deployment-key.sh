# shellcheck shell=bash
# Sourced by the deployment step so the key is removed when that step exits.
set +x
if [[ -z "${DEPLOY_SSH_PRIVATE_KEY:-}" ]]; then
  echo "The deployment SSH private key is missing." >&2
  exit 1
fi

deployment_key_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/homelab-deploy-key.XXXXXXXX") || exit 1
DEPLOY_SSH_KEY_FILE="$deployment_key_dir/key"
trap 'rm -f -- "$deployment_key_dir/key"; rmdir -- "$deployment_key_dir"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
(
  umask 077
  {
    printf '%s' "$DEPLOY_SSH_PRIVATE_KEY"
    if [[ "$DEPLOY_SSH_PRIVATE_KEY" != *$'\n' ]]; then
      printf '\n'
    fi
  } > "$DEPLOY_SSH_KEY_FILE"
) || exit 1
unset DEPLOY_SSH_PRIVATE_KEY
export DEPLOY_SSH_KEY_FILE

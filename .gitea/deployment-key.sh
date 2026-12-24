# shellcheck shell=bash
# Sourced by the deployment step so the key is removed when that step exits.
set +x
if [[ ! "${DEPLOY_SSH_PRIVATE_KEY_B64:-}" =~ ^[A-Za-z0-9+/]+={0,2}$ ]]; then
  echo "The deployment SSH credential must be a single line of base64." >&2
  exit 1
fi

deployment_key_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/homelab-deploy-key.XXXXXXXX") || exit 1
DEPLOY_SSH_KEY_FILE="$deployment_key_dir/key"
trap 'rm -f -- "$deployment_key_dir/key"; rmdir -- "$deployment_key_dir"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
(
  umask 077
  printf '%s' "$DEPLOY_SSH_PRIVATE_KEY_B64" | base64 --decode > "$DEPLOY_SSH_KEY_FILE"
) || exit 1
unset DEPLOY_SSH_PRIVATE_KEY_B64
export DEPLOY_SSH_KEY_FILE

#!/usr/bin/env bash
set -euo pipefail
umask 077

case "${1:---plan-only}" in
  --apply) apply=true ;;
  --plan-only) apply=false ;;
  *) printf 'Usage: %s [--plan-only|--apply]\n' "$0" >&2; exit 2 ;;
esac
if (( $# > 1 )); then
  printf 'Usage: %s [--plan-only|--apply]\n' "$0" >&2
  exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
tofu_bin=${TOFU_BIN:-tofu}
backend_config=${TAILNET_DNS_BACKEND_CONFIG:-config.s3.tfbackend}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
plan="$work/route.tfplan"
export TF_IN_AUTOMATION=1

"$tofu_bin" init -input=false -lockfile=readonly -backend-config="$backend_config" >"$work/init.log" 2>&1 ||
  { cat "$work/init.log" >&2; exit 1; }

status=0
"$tofu_bin" plan -input=false -lock-timeout=30s -detailed-exitcode -out="$plan" >"$work/plan.log" 2>&1 || status=$?
case "$status" in
  0) printf 'Tailnet DNS already matches the two peers.\n'; exit 0 ;;
  2) ;;
  *) cat "$work/plan.log" >&2; exit "$status" ;;
esac

"$tofu_bin" show -json "$plan" | python3 check-route.py grafana.cusack-ruth.name 192.168.7.198
if [[ "$apply" == false ]]; then
  printf 'Verified a pending in-place split DNS update.\n'
  exit 0
fi

"$tofu_bin" apply -input=false -lock-timeout=30s "$plan"

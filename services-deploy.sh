#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"

PLAYBOOK="services/infrastructure.yml"
INVENTORY="services/inventory.yml"
PLAYBOOK_SELECTED=false
EXTRA_ARGS=()

while (( $# > 0 )); do
  case "$1" in
    --playbook=*|--inventory=*)
      OPTION="${1%%=*}"
      VALUE="${1#*=}"
      ;;
    --playbook|--inventory)
      OPTION="$1"
      VALUE="${2:-}"
      if [[ -n "$VALUE" && "$VALUE" != -* ]]; then
        shift
      fi
      ;;
    --)
      shift
      EXTRA_ARGS+=("$@")
      break
      ;;
    "--private-key "*)
      # Older CI callers supplied this option and its path as one argument.
      EXTRA_ARGS+=(--private-key "${1#--private-key }")
      shift
      continue
      ;;
    -*)
      EXTRA_ARGS+=("$1")
      shift
      continue
      ;;
    *)
      if [[ "$PLAYBOOK_SELECTED" == false && ! ${EXTRA_ARGS[0]+present} ]]; then
        if [[ -f "services/$1.yml" ]]; then
          PLAYBOOK="services/$1.yml"
        elif [[ -f "$1" ]]; then
          PLAYBOOK="$1"
        elif [[ -f "services/$1" ]]; then
          PLAYBOOK="services/$1"
        else
          printf 'Unknown playbook: %s\n' "$1" >&2
          exit 2
        fi
        PLAYBOOK_SELECTED=true
      else
        EXTRA_ARGS+=("$1")
      fi
      shift
      continue
      ;;
  esac

  if [[ -z "$VALUE" || "$VALUE" == -* ]]; then
    printf 'Missing value for %s\n' "$OPTION" >&2
    exit 2
  fi
  if [[ "$OPTION" == --playbook ]]; then
    PLAYBOOK="$VALUE"
    PLAYBOOK_SELECTED=true
  else
    INVENTORY="$VALUE"
  fi
  shift
done

if [[ ! -f "$PLAYBOOK" ]]; then
  printf 'Playbook file not found: %s\n' "$PLAYBOOK" >&2
  exit 2
fi

"$SCRIPT_DIR/setup-ansible.sh"
printf 'Running Ansible playbook %s\n' "$PLAYBOOK"
if [[ ${EXTRA_ARGS[0]+present} ]]; then
  exec ansible-playbook -i "$INVENTORY" "$PLAYBOOK" "${EXTRA_ARGS[@]}"
fi
exec ansible-playbook -i "$INVENTORY" "$PLAYBOOK"

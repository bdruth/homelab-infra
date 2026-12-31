#!/bin/bash
# shellcheck disable=SC2154
set -euo pipefail

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

mode=full
if [[ ${1:-} == --pihole-backup-notification ]]; then
  mode=pihole-backup-notification
  shift
elif [[ -n "${PIHOLE_DEPLOY_BEFORE_SHA:-}" ]]; then
  mode=$(cd "$SCRIPT_DIR" && python3 infrastructure/pihole-deployment-mode.py "$PIHOLE_DEPLOY_BEFORE_SHA")
fi

if [[ $# == 1 && $1 == --locked-collections ]]; then
  "${SCRIPT_DIR}"/setup-ansible.sh --python-only
  "${SCRIPT_DIR}"/.gitea/install-ansible-collections.sh
elif [[ "$mode" != pihole-backup-notification ]]; then
  "${SCRIPT_DIR}"/setup-ansible.sh
fi

tofu --version

apply_checked_plan () (
  local plan_dir plan_file
  umask 077
  plan_dir=$(mktemp -d "${TMPDIR:-/tmp}/homelab-tofu-plan.XXXXXXXX")
  trap 'rm -rf -- "$plan_dir"' EXIT
  plan_file="$plan_dir/deployment.tfplan"

  if ! "$@" plan -input=false -out="$plan_file" >"$plan_dir/plan.log"; then
    if [[ "$1" == ./tofu-ns.sh ]]; then
      echo "The Pi-hole $2 plan failed before provisioning. If GitHub rate-limited the release lookup, wait for the limit to reset before retrying." >&2
    fi
    return 1
  fi
  tofu show -json "$plan_file" | python3 "${SCRIPT_DIR}/infrastructure/check-deployment-plan.py"
  tofu apply -input=false "$plan_file"
)

test_dns () (
  set +x
  local DNS_IP="$1" host="$2" answer i
  for i in {1..5}; do
    echo -n "Try ($i) of 5 to find DNS for $host ($DNS_IP): "
    if answer=$(dig "$host" @"$DNS_IP" +short) && [[ -n "$answer" ]]; then
      printf '%s\n' "$answer"
      echo -n "Try ($i) of 5 to find DNS for $host (default): "
      if answer=$(dig "$host" +short) && [[ -n "$answer" ]]; then
        printf '%s\n' "$answer"
        exit 0
      fi
    fi
    if (( i < 5 )); then sleep 10; fi
  done
  echo "DNS Test Failed to retrieve $host for $DNS_IP" >&2
  exit 1
)

cd "${SCRIPT_DIR}/infrastructure/dns/pihole"
if [[ "$mode" == pihole-backup-notification ]]; then
  echo "Deploying only the Pi-hole backup notification credentials."
  : "${DEPLOY_SSH_KEY_FILE:?Set DEPLOY_SSH_KEY_FILE to the Pi-hole deployment key.}"
  pihole_blue_ip=$(./tofu-ns.sh blue output -raw pihole_ip | tail -n 1)
  [[ "$pihole_blue_ip" =~ ^[0-9]+([.][0-9]+){3}$ ]] || {
    echo "Pi-hole Blue has no valid deployed IP in state." >&2
    exit 1
  }
  bash "${SCRIPT_DIR}"/infrastructure/ansible-provision.sh "$DEPLOY_SSH_KEY_FILE" \
    -i "$pihole_blue_ip," -u root -e '{"install_backup_crontab":true}' \
    --tags pihole-backup-notification "${SCRIPT_DIR}/services/pihole/main.yml"
  test_dns "$pihole_blue_ip" "example.com"
  exit
fi

apply_checked_plan ./tofu-ns.sh blue
pihole_blue_ip=$(./tofu-ns.sh blue output -raw pihole_ip | tail -n 1)
test_dns "$pihole_blue_ip" "api.github.com"
apply_checked_plan ./tofu-ns.sh green
pihole_green_ip=$(./tofu-ns.sh green output -raw pihole_ip | tail -n 1)
test_dns "$pihole_green_ip" "api.github.com"

cd "${SCRIPT_DIR}/infrastructure/dns/dns-ha"
set -x
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu
dns_ha_1_ip=$(tofu output -raw dns_ha_1_ip | tail -n 1)
test_dns "$dns_ha_1_ip" "api.github.com"
dns_ha_2_ip=$(tofu output -raw dns_ha_2_ip | tail -n 1)
test_dns "$dns_ha_2_ip" "api.github.com"
# Gate on the VIP last: both nodes can be healthy while nobody holds the VIP,
# and the VIP is the address every client is pointed at.
dns_vip=$(tofu output -raw dns_vip | tail -n 1)
test_dns "$dns_vip" "api.github.com"
if [[ "$mode" == dns-only ]]; then
  exit 0
fi

# The Matterbridge playbook checks the existing profile before provisioning.
cd "${SCRIPT_DIR}/infrastructure/matterbridge"
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu

cd "${SCRIPT_DIR}/infrastructure/wakapi"
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu

# Track-only: LXC 105 (the NUT server) has prevent_destroy and
# ignore_changes = all, so this apply never updates or replaces it.
cd "${SCRIPT_DIR}/infrastructure/ups-monitoring"
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu

#!/bin/bash
# shellcheck disable=SC2154
set -euo pipefail

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

"${SCRIPT_DIR}"/setup-ansible.sh

tofu --version

apply_checked_plan () (
  local plan_dir plan_file
  umask 077
  plan_dir=$(mktemp -d "${TMPDIR:-/tmp}/homelab-tofu-plan.XXXXXXXX")
  trap 'rm -rf -- "$plan_dir"' EXIT
  plan_file="$plan_dir/deployment.tfplan"

  "$@" plan -input=false -out="$plan_file" >"$plan_dir/plan.log"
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

# Withheld (homelab-infra-ex2): the Matterbridge state trigger matches no
# published commit, so an automatic apply would replace null_resource.
# run_ansible_playbook and rerun the old February playbook against live CT112.
# Restore this block after the guarded services/matterbridge playbook is
# published and a fresh plan is reviewed.
# cd "${SCRIPT_DIR}/infrastructure/matterbridge"
# tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
# apply_checked_plan tofu

cd "${SCRIPT_DIR}/infrastructure/wakapi"
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu

# Track-only: LXC 105 (the NUT server) has prevent_destroy and
# ignore_changes = all, so this apply never updates or replaces it.
cd "${SCRIPT_DIR}/infrastructure/ups-monitoring"
tofu init -backend-config=config.s3.tfbackend -lockfile=readonly -reconfigure
apply_checked_plan tofu

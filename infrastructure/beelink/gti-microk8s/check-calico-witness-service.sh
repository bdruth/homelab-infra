#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || ! $1 =~ ^homelab-calico-[a-z0-9-]+$ ]]; then
    printf 'Usage: %s <Calico witness namespace>\n' "${0##*/}" >&2
    exit 2
fi

namespace=$1
kubectl=(/snap/bin/microk8s.kubectl --request-timeout=4s -n "$namespace")
pod=$("${kubectl[@]}" get pod witness -o json)
pod_ip=$(jq -er '.status.podIP | select(test("^([0-9]+\\.){3}[0-9]+$"))' <<< "$pod")
pod_uid=$(jq -er '.metadata.uid' <<< "$pod")
cluster_ip=$("${kubectl[@]}" get service witness -o json |
    jq -er 'select(any(.spec.ports[]; .protocol == "TCP" and .port == 8080 and .targetPort == 8080))
        | .spec.clusterIP | select(test("^([0-9]+\\.){3}[0-9]+$"))')

deadline=$((SECONDS + 12))
while (( SECONDS < deadline )); do
    if "${kubectl[@]}" get endpointslices -l kubernetes.io/service-name=witness -o json |
        jq -e --arg ip "$pod_ip" --arg uid "$pod_uid" '
            any(.items[];
                any(.ports[]?; .port == 8080 and .protocol == "TCP")
                and any(.endpoints[]?;
                    .conditions.ready == true and .conditions.terminating != true
                    and .targetRef.uid == $uid and (.addresses | index($ip) != null)))
        ' >/dev/null &&
        timeout 4s iptables-legacy-save -t nat |
        awk -v service_ip="$cluster_ip/32" -v pod_destination="$pod_ip:8080" '
            $1 == "-A" {
                destination = protocol = port = jump = nat_target = ""
                for (i = 3; i < NF; i++) {
                    if ($i == "-d") destination = $(i + 1)
                    if ($i == "-p") protocol = $(i + 1)
                    if ($i == "--dport") port = $(i + 1)
                    if ($i == "-j") jump = $(i + 1)
                    if ($i == "--to-destination") nat_target = $(i + 1)
                }
                if ($2 == "KUBE-SERVICES" && destination == service_ip && protocol == "tcp" && port == 8080 && jump ~ /^KUBE-SVC-/)
                    service_chain = jump
                if ($2 ~ /^KUBE-SVC-/ && jump ~ /^KUBE-SEP-/)
                    endpoints[$2, jump] = 1
                if ($2 ~ /^KUBE-SEP-/ && jump == "DNAT" && nat_target == pod_destination)
                    matching_targets[$2] = 1
            }
            END {
                for (target in matching_targets)
                    if ((service_chain, target) in endpoints) exit 0
                exit 1
            }'; then
        printf 'The Calico witness EndpointSlice and Service forwarding rule are ready.\n'
        exit 0
    fi
    sleep 1
done

printf 'Timed out waiting for the Calico witness EndpointSlice and Service forwarding rule.\n' >&2
exit 1

#!/bin/sh
# Synology's iptables redirects INPUT to its managed DEFAULT_INPUT chain.
# Filter the published destination before Docker DNAT or docker-proxy.
set -eu

case "${1:-start}" in
  start|restart)
    umask 077
    exec 9>/run/agentsview-proxy-firewall.lock
    /usr/bin/flock -w 5 9
    if ! /usr/sbin/iptables -w 5 -t mangle -C PREROUTING \
      -d 192.168.7.211 -p tcp --dport 18080 ! -s 192.168.7.198 -j DROP 2>/dev/null; then
      /usr/sbin/iptables -w 5 -t mangle -I PREROUTING 1 \
        -d 192.168.7.211 -p tcp --dport 18080 ! -s 192.168.7.198 -j DROP
      echo "Restored AgentsView ingress restriction on TCP 18080"
    fi
    # Docker may create this chain after the Synology boot hook runs.
    if /usr/sbin/iptables -w 5 -S DOCKER-USER >/dev/null 2>&1; then
      /usr/sbin/iptables -w 5 -C DOCKER-USER -p tcp -m conntrack \
        --ctorigdst 192.168.7.211 --ctorigdstport 18080 \
        ! -s 192.168.7.198 -j DROP 2>/dev/null ||
      /usr/sbin/iptables -w 5 -I DOCKER-USER 1 -p tcp -m conntrack \
        --ctorigdst 192.168.7.211 --ctorigdstport 18080 \
        ! -s 192.168.7.198 -j DROP
    fi
    ;;
  stop) ;;
  *) exit 2 ;;
esac

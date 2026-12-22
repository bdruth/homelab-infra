#!/bin/bash
# Report bitmagnet PostgreSQL health to InfluxDB (database disk_monitoring, measurement postgres_health).
# Grafana alerts on a stuck query, any checksum failure, repeated errors, and on reports that stop.
# The weekly index check (bt_index_check) runs for 30+ minutes on purpose, so it is left out of the stuck-query age.
# Runs every 5 minutes from homelab-pg-health.timer as user bruth (rootless podman).
set -u
XDG_RUNTIME_DIR="/run/user/$(id -u)"
export XDG_RUNTIME_DIR
CRED=/usr/local/etc/homelab-pg-monitor.curl
URL="http://influxdb.cusack-ruth.name:8086/write?db=disk_monitoring&precision=s"
TAGS="host=ubuntu-22,db=bitmagnet"
now=$(date +%s)
# POSTGRES_USER is expanded by the shell inside the database container.
# shellcheck disable=SC2016
row=$(timeout 60 podman exec bitmagnet-postgres sh -c 'psql -X -U "$POSTGRES_USER" -d bitmagnet -At -F " " -c "
select coalesce((select checksum_failures from pg_stat_database where datname = \$\$bitmagnet\$\$), 0),
       coalesce(max(extract(epoch from now() - query_start)) filter (where state = \$\$active\$\$ and query not like \$\$%bt_index_check%\$\$), 0)::bigint,
       coalesce(max(extract(epoch from now() - xact_start)) filter (where state <> \$\$idle\$\$), 0)::bigint,
       (select count(*) from pg_index where not indisvalid),
       count(*)
from pg_stat_activity where backend_type = \$\$client backend\$\$ and pid <> pg_backend_pid()"' 2>/dev/null) || row=""
if [ -z "$row" ]; then
  line="postgres_health,$TAGS up=0i $now"
else
  read -r checksum_failures oldest_active_query_seconds oldest_xact_seconds invalid_indexes connections <<< "$row"
  errs=$(timeout 30 podman logs --since 5m bitmagnet-postgres 2>&1 | grep -c ' ERROR:  ')
  line="postgres_health,$TAGS up=1i,checksum_failures=${checksum_failures}i,oldest_active_query_seconds=${oldest_active_query_seconds}i,oldest_xact_seconds=${oldest_xact_seconds}i,invalid_indexes=${invalid_indexes}i,connections=${connections}i,errors_5m=${errs}i $now"
fi
code=$(curl -sS -K "$CRED" -o /dev/null -w '%{http_code}' --max-time 20 --data-binary "$line" "$URL")
[ "$code" = 204 ] || { echo "write failed: HTTP $code" >&2; exit 1; }

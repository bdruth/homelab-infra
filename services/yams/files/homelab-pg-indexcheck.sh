#!/bin/bash
# Weekly structural check of every btree index (including TOAST indexes) in the bitmagnet database with amcheck.
# Writes postgres_index_check to InfluxDB; failing index names go to the journal. Takes about 30 minutes.
# It cannot see GIN indexes, and it cannot see index entries that point at missing table rows.
set -u
XDG_RUNTIME_DIR="/run/user/$(id -u)"
export XDG_RUNTIME_DIR
CRED=/usr/local/etc/homelab-pg-monitor.curl
URL="http://influxdb.cusack-ruth.name:8086/write?db=disk_monitoring&precision=s"
TAGS="host=ubuntu-22,db=bitmagnet"
start=$(date +%s)
# POSTGRES_USER is expanded by the shell inside the database container.
# shellcheck disable=SC2016
out=$(timeout 10800 podman exec -i bitmagnet-postgres sh -c 'psql -X -U "$POSTGRES_USER" -d bitmagnet -v ON_ERROR_STOP=1 2>&1' <<'SQL'
set lock_timeout = '30s';
create extension if not exists amcheck;
do $$
declare r record; good int := 0; bad int := 0;
begin
  for r in select i.indexrelid as oid, c.relname
           from pg_index i
           join pg_class c on c.oid = i.indexrelid
           join pg_am am on am.oid = c.relam
           where am.amname = 'btree' and i.indisvalid
             and c.relnamespace not in ('pg_catalog'::regnamespace, 'information_schema'::regnamespace)
           order by pg_relation_size(i.indexrelid)
  loop
    begin
      perform bt_index_check(r.oid);
      good := good + 1;
    exception when others then
      bad := bad + 1;
      raise notice 'BTFAIL % : %', r.relname, sqlerrm;
    end;
  end loop;
  raise notice 'BTSUMMARY ok=% fail=%', good, bad;
end $$;
SQL
)
rc=$?
dur=$(( $(date +%s) - start ))
echo "$out" | grep -E 'BTFAIL|BTSUMMARY|ERROR' | logger -t homelab-pg-indexcheck
summary=$(echo "$out" | sed -n 's/.*BTSUMMARY ok=\([0-9]*\) fail=\([0-9]*\).*/\1 \2/p')
if [ "$rc" -ne 0 ] || [ -z "$summary" ]; then
  line="postgres_index_check,$TAGS checked=0i,failed=1i,error=1i,duration_seconds=${dur}i $(date +%s)"
else
  read -r good bad <<< "$summary"
  line="postgres_index_check,$TAGS checked=$((good + bad))i,failed=${bad}i,error=0i,duration_seconds=${dur}i $(date +%s)"
fi
code=$(curl -sS -K "$CRED" -o /dev/null -w '%{http_code}' --max-time 20 --data-binary "$line" "$URL")
[ "$code" = 204 ] || { echo "write failed: HTTP $code" >&2; exit 1; }
echo "$line" | logger -t homelab-pg-indexcheck

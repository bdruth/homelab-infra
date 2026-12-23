#!/bin/bash
set -euo pipefail

state_dir=/var/lib/graylog-asrock.PR7zucvq
compose_dir="$state_dir/local/etc/docker/compose/graylog"
volume_dir="$state_dir/local/var/lib/containers/storage/volumes"
internal_network=graylog-asrock-isolated
edge_network=graylog-asrock-edge

case "${1:-}" in
  mongo)
    exec /usr/bin/podman create \
      --name graylog-asrock-mongo --cgroups=split --pull=never \
      --network "$internal_network" --network-alias mongodb \
      --memory 768m --memory-swap 768m --cpus 2 \
      --volume "$state_dir/working/mongodb:/data/db" \
      --volume "$volume_dir/e3c8e30726d4cbe5f8a627c06f08d316eec5766b16e731d1a0fb88ebd058aeb8/_data:/data/configdb" \
      docker.io/library/mongo@sha256:d819ca7f8e564eb253ae6dc9cac330386c56e6919f3570a74c04f04679433117 \
      mongod --wiredTigerCacheSizeGB 0.25
    ;;
  node)
    exec /usr/bin/podman create \
      --name graylog-asrock-node --cgroups=split --hostname datanode --pull=never \
      --network "$internal_network" --network-alias datanode \
      --memory 2304m --memory-swap 2304m --cpus 2 \
      --env-file "$state_dir/datanode.env" \
      --env GRAYLOG_DATANODE_OPENSEARCH_HEAP=768m \
      --env DATANODE_JVM_OPTIONS_FILE=/etc/graylog/datanode/manager.options \
      --volume "$state_dir/manager.options:/etc/graylog/datanode/manager.options:ro" \
      --volume "$state_dir/working/datanode:/var/lib/graylog-datanode" \
      --volume "$compose_dir/opensearch-overrides.conf:/etc/graylog/datanode/opensearch-overrides.conf:ro" \
      --volume /srv/graylog-snapshots/repository:/var/lib/graylog-datanode/snapshot-repository:rw \
      --env GRAYLOG_DATANODE_PATH_REPO=/var/lib/graylog-datanode/snapshot-repository \
      --env HOME=/root \
      docker.io/graylog/graylog-datanode@sha256:c5ddfe3c9dd3310279620094f23f2c5b039e9204e02477c9abe2c421390a0912
    ;;
  app)
    exec /usr/bin/podman create \
      --name graylog-asrock-app --cgroups=split --hostname server --pull=never \
      --network "$edge_network" --network "$internal_network" \
      --network-alias graylog --network-alias server \
      --publish 9000:9000/tcp --publish 12201:12201/tcp \
      --publish 5140:5140/tcp --publish 5140:5140/udp \
      --memory 1280m --memory-swap 1280m --cpus 2 \
      --env-file "$state_dir/graylog.env" \
      --env 'GRAYLOG_SERVER_JAVA_OPTS=-Xms512m -Xmx512m' \
      --env GRAYLOG_HTTP_EXTERNAL_URI=https://graylog.cusack-ruth.name/ \
      --volume "$volume_dir/25b5d14ebfb703541bfe28ca69f48de6797b6611f57902e77b2af90aeddfb0d1/_data:/usr/share/graylog/data" \
      --volume "$state_dir/working/data:/usr/share/graylog/data/data" \
      --volume "$state_dir/working/journal-live:/usr/share/graylog/data/journal" \
      --volume "$compose_dir/graylog.conf:/usr/share/graylog/data/config/graylog.conf:ro" \
      --volume "$compose_dir/plugins/graylog-plugin-push-notification-2.1.0-SNAPSHOT.jar:/usr/share/graylog/plugin/graylog-plugin-push-notification-2.1.0-SNAPSHOT.jar:ro" \
      --env HOME=/usr/share/graylog \
      docker.io/graylog/graylog@sha256:1c4759b8d71a51fdb5dca2baa5dc9fb15ffb8fd5e9faafed57d7580a894ee69f
    ;;
  *)
    printf 'Usage: %s {mongo|node|app}\n' "$0" >&2
    exit 2
    ;;
esac

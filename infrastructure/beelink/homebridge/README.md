# Beelink home automation

The native Compose project in `/etc/docker/compose/homebridge` runs Homebridge, Mosquitto, and Node-RED. This repository records the Homebridge, Mosquitto, and Node-RED overrides for that project. Its base Compose file and application data live on Beelink.

## Homebridge

The production trials with the original Hubitat Maker API 0.5.3 package rolled back after Homebridge failed HAP discovery. That package sent Maker API requests over HTTP even with a configured HTTPS URL. The repaired plugin uses the configured HTTPS endpoint. Verify discovery on Beelink during each rollout. The original recovery image runs Homebridge 1.11.1.

The TP-Link Smart Home plugin is pinned to 8.0.4 for accessory category compatibility with Homebridge 2.6. [TP-Link Smart Home 8.0.4 release](https://github.com/plasticrake/homebridge-tplink-smarthome/releases/tag/v8.0.4)

## Build and dependencies

The Dockerfile pins the publisher's Linux AMD64 container and replaces Node with the tested 22.24.0 binary. Verify this archive and its extracted `bin/node` against the recorded SHA-256 values before building.

| Node.js artifact | SHA-256 |
| --- | --- |
| `node-v22.24.0-linux-x64.tar.xz` | `d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2` |
| `node` from that archive | `72e21d4997cdf1d1b4046a02d2d8556a5efae6d1d734d077674bc6b1e83a117e` |

Place the extracted binary beside the Dockerfile as `node` and build the local tag.

```sh
podman build --platform linux/amd64 -t localhost/homelab/homebridge:2.6.0-node22.24.0 .
```

The package lock records the tested Homebridge 2.6.0, Hubitat Maker API 0.5.3, and MQTT 1.0.2 dependency closure. Restore the verified dependency tree into the candidate copy of `/opt/homebridge`. The two local plugin packages remain in Beelink's protected recovery media.

| Mount-relative package | SHA-256 |
| --- | --- |
| `plugin-media/homebridge-automation-switches-3.2.1.tgz` | `6bc3129704afbedfafcfe3b91afd8e383193c1134245dbab899692b5863f7f93` |
| Original Hubitat Maker API 0.5.3 archive | `550d498cbc86250488103b4c8a5171304369d3ef9c9072a7916f9d260d5cc534` |
| Repaired `hubitat-media/hubitat.tgz` | `1bdd9cc864548ea87c189378b60c49a7d475e6e4f4d4cea21d82c2241f1020af` |

Build the repaired archive before preparing the dependency tree. The package lock pins the repaired archive.

```sh
python3 prepare-hubitat.py original-hubitat-0.5.3.tgz hubitat-media/hubitat.tgz
```

The override uses these directories and the prepared npm cache under `/opt/homebridge-assets/2.6.0`. Compose uses the local image with pulls disabled. Homebridge package management retains its normal npm settings and uses the mounted cache.

## Upgrade and recovery

Before switching, rehearse both images on separate copies of current Homebridge state with external networking disconnected. Keep a quiesced copy of the original profile, including pairing state, and retain the original pinned image. Compare both Compose models and confirm the sibling services are identical.

Install the verified override alongside the base Compose file and start only Homebridge.

```sh
docker compose up -d --no-deps --pull never homebridge
```

Verify the UI, existing HAP advertisements, accessory identities, pairing records, and sibling container start times. Homebridge 2.6.0 increases the HomeKit configuration number on first start. Check an existing bridge in Apple Home after the upgrade. [Homebridge 2.6.0 release notes](https://github.com/homebridge/homebridge/releases/tag/v2.6.0)

To recover, stop Homebridge, keep the candidate profile in a separate directory, restore the original profile and saved Compose arrangement, then run the same Homebridge-only start. Confirm the original version, HAP advertisements, and pairing records.

## Mosquitto

The broker runs Mosquitto 2.1.4 from the pinned Linux AMD64 image. Preserve the two settings in `mosquitto-compat.conf` in the native `/opt/mosquitto/conf/mosquitto.conf`. They retain Mosquitto 2.0's single delivery for overlapping subscriptions and its MQTT packet-size allowance. Keep the existing password file and persistence paths in place.

Test the candidate against an isolated copy of the broker database. Keep a fresh quiesced copy of the database and the original files before applying the override and broker configuration. Start only the broker with `docker compose up -d --no-deps --pull never mosquitto` and verify retained messages and returning clients.
For rollback, restore the previous Compose override and broker configuration and use the same scoped start. The exact 2.0.23 image reopened the database written by 2.1.4 in rehearsal, including a new retained message and a queued session.

## Node-RED

The project runs [Node-RED 5.0.12](https://github.com/node-red/node-red/releases/tag/5.0.12) with the flow store mounted from `/opt/nodered`. The override records the deployed image digest. Compare the complete rendered project with `docker compose config` before installing an override that records an existing pin.

For an image upgrade, save the original override and take a quiesced copy of the flow store. Test the candidate with a copy of the flows in an isolated environment before applying the override and starting only Node-RED.

```sh
docker compose up -d --no-deps --pull never nodered
```

Verify the editor, the existing flow store, and integration health. For rollback, restore the saved override and original flow store, then use the same Node-RED-only start.

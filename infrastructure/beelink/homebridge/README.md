# Beelink Homebridge

The native Compose project in `/etc/docker/compose/homebridge` runs Homebridge, Mosquitto, and Node-RED. This repository records the Homebridge-only override for that project. Its base Compose file and application data live on Beelink.

The production trials with the original Hubitat Maker API 0.5.3 package rolled back after Homebridge failed HAP discovery. That package sent Maker API requests over HTTP even with a configured HTTPS URL. The repaired plugin uses the configured HTTPS endpoint. Verify discovery on Beelink during each rollout. The original recovery image runs Homebridge 1.11.1.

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

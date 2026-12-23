# Synology backup publisher alerts

The Channels DVR and Excalidraw Redis export services use the same DSM
administrator notification mechanism as the PostgreSQL checkpoint. Failed
services also save a root-only receipt with their exit status and recent journal
entries under `/volume1/@homelab-publisher-failures`. The notification identifies
the backup and receipt without quoting application output.

Install `alert.sh` as `/usr/local/libexec/homelab-nas-publisher-alert` with
mode `0755`. Install `homelab-nas-publisher-alert@.service` in
`/etc/systemd/system` with mode `0644`. Copy `on-failure.conf` with mode `0644`
into each of these existing services' drop-in directories:

- `/etc/systemd/system/homelab-channels-native-backup.service.d/`
- `/etc/systemd/system/homelab-excalidraw-redis-backup.service.d/`

Validate the units with `systemd-analyze verify`, reload systemd and check that
`systemctl show -p OnFailure` on each publisher names its own alert instance.
Confirm both timers retain their next scheduled run. This change only requires a
manager reload. To roll back, remove the two added drop-ins and reload systemd.

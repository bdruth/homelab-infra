#!/usr/bin/env bash

/usr/bin/systemctl stop pkg-ContainerManager-dockerd || { echo "stopping Docker failed. Aborting script."; exit 1; }
/var/packages/HyperBackup/target/bin/img_backup -B -w -k 14 || { echo "Docker backup failed. Attempting to restart Docker before exiting."; /usr/bin/systemctl start pkg-ContainerManager-dockerd; exit 1; }
/usr/bin/systemctl start pkg-ContainerManager-dockerd || { echo "restarting Docker failed. Exiting with error."; exit 1; }

echo "All commands completed successfully."
exit 0

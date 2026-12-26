# Synology LibreSpeed 6.3.3

The native Compose project runs one service named `librespeed`. The upgrade changes only the publisher image pin.
Apply the controller in an admitted maintenance window with an idle NAS, an idle LibreSpeed instance, and both image
digests already cached. The controller stops only LibreSpeed and checks a quiesced copy of its native configuration and
SQLite data before starting the candidate.

The private stage for `homelab-infra-s1a.90` contains the original and rendered candidate Compose files, SQLite audit,
isolated restore proof, and the storage-readiness probe with its dependencies. Copy `cutover-633.sh` and `rollback.sh`
into that stage and include both in `SHA256SUMS`. Verify the sealed stage on Synology before running:

```sh
sudo -n /bin/bash ./cutover-633.sh --preflight
```

After preflight confirms the exact incumbent and cached candidate, use `--apply 25` to require a maximum of 25%
Volume1 busy time during the native readiness probe. Watch the terminal result and verify the ordinary routed frontend,
upload and download, and unchanged neighboring containers. The normal CI path does not deploy this manually managed
project.

On failed verification, the controller restores the previous image and config only when the stopped candidate's SQLite
fingerprint still matches the quiesced backup. If the fingerprint differs or cannot be read, the controller keeps both
data copies and attempts to restart the exact candidate container with its existing Compose settings. The original
failed cutover still exits nonzero. `candidate-retained` means the resumed candidate passed the native HTTP check.
`rolled-back` means the previous application passed it. If neither receipt exists, use the saved data and recovery
logs to diagnose the actual service state before another attempt.

Run `bash infrastructure/nas/librespeed/test-rollback.sh` to verify the guarded rollback branches without a NAS or
Docker.

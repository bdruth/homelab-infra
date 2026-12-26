# Synology Watchtower

The image in `watchtower.override.yml` pins Watchtower 1.26.0 for the Synology
Compose project at `/volume1/docker/compose/watchtower`.

Copy just the image reference into the host's existing
`docker-compose.override.yml`. Compare the rendered project before and after
to verify that only the image changes. The existing daily scan is at
4:17 p.m. America/Chicago. The service selects opted-in containers and leaves
updates on startup and image cleanup disabled.

Wait for a quiet NAS period before the regular scan. Keep the previous image
cached and back up the original override. Recreate only `watchtower` using
Compose with `--no-deps --no-build --pull never`. Verify that Watchtower is
healthy and schedules its first scan for 4:17 p.m. Observe the normal scan and
check its completion summary and that containers outside the opt-in set kept
their running instances.

For rollback, restore the saved override and recreate just `watchtower` from
the cached previous image. Verify the original schedule.

# Channels DVR browser image

The NAS Compose project uses this Linux AMD64 image for the system packages
and Chrome. The Channels DVR engine and its configuration live on the existing
bind mount. The launcher uses the existing engine when present.

Build and tag the candidate with the full Chrome version from the Dockerfile.

```sh
docker build --platform linux/amd64 \
  --tag channels-dvr:local-bookworm-chrome159.0.8154.112 \
  infrastructure/nas/channels-dvr
```

Check the installed package and the version marker. For a start test, give the
candidate a private copy of the vendor engine and a separate data directory,
with networking disabled. Test Chrome with a synthetic page. Keep production
recording files, settings and accounts out of the fixture.

Use the existing native Compose project to change only the image. Check that
the NAS storage is quiet and the DVR has no active streams or recording jobs.
Keep the old image and Compose file, and checksum a current DVR database
backup. After the switch, verify the browser version, DVR health, library and
jobs. If the new image fails, restore the original Compose file and restart
the same service with its previous image.

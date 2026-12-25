FROM docker.io/homebridge/homebridge@sha256:882d284560b42813e6b50847a1f10d3f58927ec75e5adb194fc3c1554b5dec71
COPY --chmod=0755 node /opt/homebridge/bin/node
RUN test "$(/opt/homebridge/bin/node --version)" = v22.24.0

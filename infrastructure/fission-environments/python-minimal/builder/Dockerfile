FROM ghcr.io/fission/builder@sha256:b334c39a438d535b2058105fa6bf245574a65fe27dded6d32a306f186f6c931e AS upstream

FROM python:3.13.18-alpine3.23@sha256:f9a9704946281a492ad813560c8fd26d81bd9b81197db8acea2c0e46d18b713d

COPY --from=upstream /builder /builder
COPY apk-packages.amd64.txt /tmp/fission-apk-packages.txt
RUN xargs apk add --no-cache < /tmp/fission-apk-packages.txt \
    && rm /tmp/fission-apk-packages.txt

COPY --chmod=0755 defaultBuildCmd /usr/local/bin/build
EXPOSE 8001

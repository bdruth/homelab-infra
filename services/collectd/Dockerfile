FROM docker.io/library/debian:13-slim@sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends collectd-core=5.12.0-26 libgcrypt20 liboping0 \
    && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["/usr/sbin/collectd"]
CMD ["-f", "-C", "/etc/collectd/collectd.conf"]

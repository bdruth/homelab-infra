FROM docker.io/library/telegraf:1.41.0@sha256:f3b7daac8bab37ee375181d33da63a19cdd61e330816a45cdf45898192c04bb7
RUN sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && grep -q '^Components: main non-free$' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends snmp snmp-mibs-downloader \
    && rm -rf /var/lib/apt/lists/*

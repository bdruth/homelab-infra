FROM docker.io/library/telegraf:1.40.3@sha256:9c656a6d7f58ae327fab266b0acba299bfb2ea0b4e0ac92e0b21b1919d1320ee

#RUN sed -i -e's/ main/ main contrib non-free/g' /etc/apt/sources.list && \
RUN  DEBIAN_FRONTEND=noninteractive apt-get update && \
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    jq \
    snmp \
    python3 \
    nut-client

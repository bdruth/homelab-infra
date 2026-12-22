FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS build

RUN apk add --no-cache build-base ca-certificates openssl-dev

WORKDIR /src/iperf
RUN wget -qO /tmp/iperf.tar.gz https://downloads.es.net/pub/iperf/iperf-3.22.1.tar.gz \
    && echo 'de018b5252e2a7068c89fac8b35a295d83334f2b7814aa9532a2a8107b04a4a9  /tmp/iperf.tar.gz' | sha256sum -c - \
    && tar -xzf /tmp/iperf.tar.gz --strip-components=1 \
    && ./configure --disable-shared --enable-static \
    && make -j1 \
    && make check

FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2

RUN apk add --no-cache libcrypto3
COPY --from=build /src/iperf/src/iperf3 /usr/local/bin/iperf3
COPY --from=build /src/iperf/LICENSE /usr/share/licenses/iperf3/LICENSE
RUN iperf3 --version

USER 65534:65534
ENTRYPOINT ["/usr/local/bin/iperf3"]
CMD ["-s"]

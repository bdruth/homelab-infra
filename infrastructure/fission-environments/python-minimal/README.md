# Fission Python environment

GTi runs the versioned `python-minimal-20261204` environment. The Python
sources, builder entrypoint, and build locks here came from the verified
archives of the images that environment uses. The sources derive from
Fission Environments commit `c679ff68371ec779f87e855987157a52f05ea8dd`.
`DEPLOYED-INPUTS.SHA256SUMS` records the recovered inputs.

| Component | Deployed registry reference |
| --- | --- |
| Runtime | `localhost:32000/python-env@sha256:9080765ce1c1792083a3f332c52a541289a7da2c480d50ef28dba2f727ad026f` |
| Builder | `localhost:32000/python-build@sha256:beb2d9812428616a5775ad0d2ecf16f08f3aa47b243d10c326ca02992ead3752` |

The deployed manifests refer to image configs
`0dce3e13815d3ed5e9e426dace0399fe3cc5303c7b5954ab98ad02a74dd10326`
and `5182a355db311c5367b6231134e9e940b3f7df27d8da1e1e94c266dc2f38370e`,
respectively. Keep the checksum-verified release archives for recovery of
that exact pair.

## Build locally

Run from this directory with Docker Buildx and Linux/AMD64 support.

```sh
shasum -a 256 -c DEPLOYED-INPUTS.SHA256SUMS
docker buildx build --load --platform linux/amd64 -t python-env:local runtime
docker buildx build --load --platform linux/amd64 -t python-build:local builder
```

The runtime build pins `libffi` and `libffi-dev` to `3.8.3-r0` because
the official Alpine 3.23 mirror has retired `3.8.2-r0`. The file
`runtime/apk-packages.deployed-amd64.txt` retains the original lock.
The other APK versions and the hash-pinned Python requirements remain
the recovered versions. [Alpine 3.23 AMD64 package index][alpine].

Registry publication and a change to the Fission environment references
are separate deployment steps.

[alpine]: https://dl-cdn.alpinelinux.org/alpine/v3.23/main/x86_64/

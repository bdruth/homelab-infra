# Fission Python images

The runtime and builder are used by the `edenbotanicals` and `python-minimal`
environments on GTi. The Python source derives from Fission Environments
commit `c679ff68371ec779f87e855987157a52f05ea8dd` and includes the deployed
local server and dependency changes. Both Dockerfiles pin the Python base.
The builder also pins the Fission 1.27.0 image that supplies `/builder`.
See the included Apache 2.0 license and notice.

These GTi registry references were verified against the release archives for
`python-minimal-20261204`.

| Component | Archived registry reference |
| --- | --- |
| Runtime | `localhost:32000/python-env@sha256:9080765ce1c1792083a3f332c52a541289a7da2c480d50ef28dba2f727ad026f` |
| Builder | `localhost:32000/python-build@sha256:beb2d9812428616a5775ad0d2ecf16f08f3aa47b243d10c326ca02992ead3752` |

The matching image configs are
`0dce3e13815d3ed5e9e426dace0399fe3cc5303c7b5954ab98ad02a74dd10326`
and `5182a355db311c5367b6231134e9e940b3f7df27d8da1e1e94c266dc2f38370e`.
Use the checksum-verified release archives to recover that exact pair.

## Build locally

From the repository root with Docker Buildx and Linux/AMD64 support:

```sh
(cd images/fission-python && shasum -a 256 -c DEPLOYED-INPUTS.SHA256SUMS)
docker buildx build --platform linux/amd64 --load -t fission-python:runtime images/fission-python/runtime
docker buildx build --platform linux/amd64 --load -t fission-python:builder images/fission-python/builder
```

The runtime build uses `runtime/requirements.txt` and the shared
`runtime/urllib3-requirements.txt` lock. The checksum manifest verifies
`runtime/requirements.deployed.txt` against the archived deployment.

The runtime build verifies the hashes of its Python distributions and the
setuptools wheel used to build bjoern and MarkupSafe. It removes setuptools
after installing the runtime dependencies. Update the version and hash
together when changing a Python dependency.

The current runtime lock pins `libffi` and `libffi-dev` to `3.8.3-r0`
because the official Alpine 3.23 mirror retired `3.8.2-r0`.
`runtime/apk-packages.deployed-amd64.txt` preserves the original lock.
The builder recipe uses the existing quoted `defaultBuildCmd`.
`builder/defaultBuildCmd.deployed` preserves the exact archived entrypoint.
The checksum manifest covers the recovered inputs.

## Build the urllib3 patch for the current GTi runtime

The GTi Fission environments `edenbotanicals` and `python-minimal` run the
patched image `localhost:32000/python-env@sha256:2002456035ac2f8903ff22d97ef026dc25410bfd19e07f5da3d1a84843099c42`.
The patch builds from the previous runtime digest pinned in
`runtime/Dockerfile.urllib3`. Keep that digest available for rollback.
The shared lock pins the [urllib3 2.8.1 security release](https://urllib3.readthedocs.io/en/stable/changelog.html#id1).

Run on GTi with access to the loopback registry.

```sh
base=$(awk 'NR == 1 {print $2}' images/fission-python/runtime/Dockerfile.urllib3)
podman pull --tls-verify=false "$base"
podman build --pull=never --platform linux/amd64 \
  -f images/fission-python/runtime/Dockerfile.urllib3 \
  -t localhost/fission-python:urllib3-2.8.1 images/fission-python/runtime
```

Verify both built images and retain the known-good release archives before
publishing any new image digest or changing either Fission environment.

## Patch the dated GTi environments

The `edenbotanicals-20261204` and `python-minimal-20261204` environments
use a separate runtime base. The Fraterworks worker uses the latter.
Use the dated recipe to retain its existing Sentry version and update urllib3.

The verified patch image is
`localhost:32000/python-env@sha256:9fa659ff02ac91135bb8d44fd96a23d217d2983df75c591d089a4505066e97c8`.
The original dated runtime digest in the table above remains the rollback image.

On GTi, prepare a private build context with the hashed wheel and
`urllib3-requirements.txt` from the runtime directory.

```sh
runtime=images/fission-python/runtime
recipe="$runtime/Dockerfile.urllib3-dated"
base=$(awk 'NR == 1 {print $2}' "$recipe")
build_dir=$(mktemp -d)
cp "$runtime/urllib3-requirements.txt" "$build_dir/"
python3 -m pip download --no-deps --require-hashes --only-binary=:all: \
  -r "$build_dir/urllib3-requirements.txt" -d "$build_dir"
podman pull --tls-verify=false "$base"
podman build --pull=never --network none --platform linux/amd64 \
  -f "$recipe" -t localhost/fission-python:dated-urllib3-2.8.1 "$build_dir"
```

Verify the regular handler and rollback using a temporary Fission environment.
Then roll the dated environments one at a time while the scraper queue is idle.

[Alpine 3.23 AMD64 package index](https://dl-cdn.alpinelinux.org/alpine/v3.23/main/x86_64/)

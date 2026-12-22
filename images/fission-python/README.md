# Fission Python images

The runtime and builder source here corresponds to the Python images used by
the `edenbotanicals` and `python-minimal` environments on GTi. The runtime is
based on `fission/environments` at `c679ff68371ec779f87e855987157a52f05ea8dd`
and includes the deployed local server and Python dependency changes. Both
Dockerfiles pin the Python base, and the builder pins the upstream Fission
1.27.0 image that supplies `/builder`. See the included Apache 2.0 license.

Build the Linux AMD64 images locally from the repository root.

```sh
docker buildx build --platform linux/amd64 --load -t fission-python:runtime images/fission-python/runtime
docker buildx build --platform linux/amd64 --load -t fission-python:builder images/fission-python/builder
```

The Linux AMD64 runtime build verifies the SHA-256 of its Python distributions
and the setuptools wheel used to build bjoern and MarkupSafe. The build removes
setuptools after installing the runtime dependencies. Update the version and
hash together when changing a Python dependency. Each image also pins the
Alpine packages added to or upgraded over the base image in its
`apk-packages.amd64.txt`. Update and verify the package list when changing the
base image or when the Alpine repository retires a pinned version.
The deployed registry manifests are tracked in `homelab-infra-1pw.2`. Verify the
built images and retain the known-good images before publishing a new digest or
changing either environment.

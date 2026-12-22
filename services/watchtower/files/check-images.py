#!/usr/bin/env python3
"""Report available public image updates for explicitly opted-in Podman containers."""

import hashlib
import json
import platform
import re
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
PUBLIC_TAG = re.compile(r"docker\.io/([a-z0-9_./-]+):([a-zA-Z0-9_.-]+)")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
MAX_DOCUMENT_BYTES = 2_000_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep the repository-scoped token on the registry host.
        return None


def read_json(opener, request, expected_digest=None):
    with opener.open(request, timeout=10) as response:
        body = response.read(MAX_DOCUMENT_BYTES + 1)
        if len(body) > MAX_DOCUMENT_BYTES:
            raise ValueError("registry document exceeds size limit")
        if expected_digest is not None:
            digest = "sha256:" + hashlib.sha256(body).hexdigest()
            if response.headers["Docker-Content-Digest"] != digest:
                raise ValueError("registry manifest digest does not match response")
            if expected_digest and expected_digest != digest:
                raise ValueError("registry manifest digest does not match index")
    return json.loads(body)


def publisher_config(opener, repo, tag):
    query = urlencode({"service": "registry.docker.io", "scope": f"repository:{repo}:pull"})
    token = read_json(opener, f"https://auth.docker.io/token?{query}")["token"]
    headers = {
        "Accept": ", ".join(INDEX_TYPES + MANIFEST_TYPES),
        "Authorization": f"Bearer {token}",
    }
    base = f"https://registry-1.docker.io/v2/{repo}/manifests/"
    document = read_json(opener, Request(base + tag, headers=headers), expected_digest="")
    if document["mediaType"] in INDEX_TYPES:
        linux_amd64 = [
            entry["digest"]
            for entry in document["manifests"]
            if entry.get("platform", {}).get("os") == "linux"
            and entry.get("platform", {}).get("architecture") == "amd64"
        ]
        if len(linux_amd64) != 1 or not DIGEST.fullmatch(linux_amd64[0]):
            raise ValueError("registry index lacks a unique Linux amd64 manifest")
        digest = linux_amd64[0]
        document = read_json(opener, Request(base + digest, headers=headers), expected_digest=digest)
    if document["mediaType"] not in MANIFEST_TYPES:
        raise ValueError("unsupported registry manifest type")
    digest = document["config"]["digest"]
    if not DIGEST.fullmatch(digest):
        raise ValueError("invalid image config digest")
    return digest


def opted_in_containers():
    result = subprocess.run(
        [
            "/usr/bin/podman", "ps", "--no-trunc",
            "--filter", "label=com.centurylinklabs.watchtower.enable=true",
            "--format", "{{.Names}} {{.Image}} {{.ID}}",
        ],
        capture_output=True, check=True, text=True, timeout=15,
    )
    return {name: (ref, container_id) for name, ref, container_id in
            (line.split() for line in result.stdout.splitlines())}


def running_config(container_id):
    result = subprocess.run(
        ["/usr/bin/podman", "inspect", "--type", "container", "--format", "{{.Image}}", container_id],
        capture_output=True, check=True, text=True, timeout=15,
    )
    digest = "sha256:" + result.stdout.strip().removeprefix("sha256:")
    if not DIGEST.fullmatch(digest):
        raise ValueError("Podman returned an invalid running image ID")
    return digest


def main(config_path):
    if platform.machine() != "x86_64" or platform.system() != "Linux":
        raise ValueError("this checker supports Linux amd64")
    with open(config_path, encoding="utf-8") as config_file:
        approved = json.load(config_file)

    opener = build_opener(ProxyHandler({}), NoRedirect())
    before = opted_in_containers()
    findings = {}
    for name, approved_ref in sorted(approved.items()):
        match = PUBLIC_TAG.fullmatch(approved_ref)
        if not match:
            raise ValueError(f"invalid approved public Docker Hub tag for {name}")
        actual = before.get(name)
        if actual is None or actual[0] != approved_ref:
            findings[name] = "missing_or_changed_opt_in"
        else:
            candidate = publisher_config(opener, *match.groups())
            findings[name] = "current" if candidate == running_config(actual[1]) else "update_available"

    if opted_in_containers() != before:
        raise RuntimeError("opted-in container inventory changed during the check")
    print(json.dumps({"findings": findings, "other_opt_ins": sorted(before.keys() - approved.keys())}))
    return int("missing_or_changed_opt_in" in findings.values())


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except (IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"image check failed ({type(exc).__name__})", file=sys.stderr)
        sys.exit(1)

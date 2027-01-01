#!/usr/bin/env python3
"""Verify sealed S3 data against a disposable RustFS copy on a private network."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import time


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identity(bucket, key, version):
    return bucket, key, None if version in (None, "", "null") else version


def object_metadata(kind, latest, size, etag):
    return kind, latest, size, etag.strip('"') if etag is not None else None


def load_mappings(paths):
    expected = {}
    for path in paths:
        require(path.is_file() and not path.is_symlink(), "Mapping must be a regular file")
        entries = (path.parent / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        target = re.compile(rf"^([0-9a-f]{{64}}) [ *](?:\./)?{re.escape(path.name)}$")
        seals = [match[1] for line in entries if (match := target.fullmatch(line))]
        raw = path.read_bytes()
        require(seals == [sha256(raw).hexdigest()], "Mapping checksum differs from its seal")
        for line in raw.splitlines():
            row = json.loads(line)
            key = identity(row["bucket"], row["key"], row["target_version"])
            require(key not in expected, "Duplicate target identity in mappings")
            kind, size, checksum = row["kind"], row["size"], row.get("sha256")
            require(kind in ("Version", "DeleteMarker") and type(size) is int and size >= 0
                    and type(row["latest"]) is bool, "Invalid mapped object metadata")
            if kind == "Version":
                require(isinstance(checksum, str) and re.fullmatch(r"[0-9a-f]{64}", checksum)
                        and isinstance(row.get("etag"), str), "Missing mapped payload checksum or ETag")
            else:
                require(size == 0 and checksum is None, "Unexpected delete-marker payload")
            expected[key] = (object_metadata(kind, row["latest"], size, row.get("etag")), checksum)
    require(expected, "No mapped target identities")
    return expected


def inventory(expected):
    return {
        "buckets_expected": len({bucket for bucket, _, _ in expected}),
        "target_identities_expected": len(expected),
        "current_keys_expected": sum(kind == "Version" and latest for (kind, latest, _, _), _ in expected.values()),
        "target_payload_bytes_expected": sum(metadata[2] for metadata, _ in expected.values()),
    }


def examine(server, expected, checkpoint):
    buckets = {bucket for bucket, _, _ in expected}
    require({row["Name"] for row in server.list_buckets()["Buckets"]} == buckets, "Bucket inventory differs")
    observed = {}
    for bucket in sorted(buckets):
        checkpoint()
        pages = server.get_paginator("list_object_versions").paginate(Bucket=bucket)
        for page in pages:
            checkpoint()
            for collection, kind in (("Versions", "Version"), ("DeleteMarkers", "DeleteMarker")):
                for row in page.get(collection, ()):
                    key = identity(bucket, row["Key"], row.get("VersionId"))
                    require(key not in observed, "Duplicate target identity in S3 listing")
                    observed[key] = object_metadata(kind, row["IsLatest"], row.get("Size", 0), row.get("ETag"))
    metadata = {key: record[0] for key, record in expected.items()}
    if observed != metadata:
        shared = observed.keys() & metadata.keys()
        changed = sum(observed[key] != metadata[key] for key in shared)
        raise ValueError(f"S3 listing differs: missing={len(expected.keys() - observed.keys())}, "
                         f"extra={len(observed.keys() - expected.keys())}, changed={changed}")

    verified = total = 0
    for (bucket, key, version), ((kind, latest, size, etag), checksum) in expected.items():
        if kind == "DeleteMarker":
            continue
        checkpoint()
        request = {"Bucket": bucket, "Key": key}
        if version is not None:
            request["VersionId"] = version
        elif not latest:
            # Omitting VersionId reads the current object, which may be a delete marker.
            request["VersionId"] = "null"
        response = server.get_object(**request)
        with response["Body"] as stream:
            response_version = identity(bucket, key, response.get("VersionId"))[2]
            require((response["ContentLength"], response["ETag"].strip('"'), response_version)
                    == (size, etag, version), "GET metadata differs from the S3 listing")
            digest, length = sha256(), 0
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checkpoint()
                digest.update(block)
                length += len(block)
            require((length, digest.hexdigest()) == (size, checksum), "Restored payload size or SHA-256 differs")
        total += length
        verified += 1
    return {"buckets_verified": len(buckets), "identities_verified": len(expected),
            "delete_markers_verified": len(expected) - verified,
            "payloads_verified": verified, "payload_bytes_verified": total}


def inspect_fixture(docker, name, root, image):
    response = subprocess.run([docker, "--host=unix:///var/run/docker.sock", "container", "inspect", name],
                              check=True, capture_output=True, text=True, timeout=10)
    container, = json.loads(response.stdout)
    state, host = container["State"], container["HostConfig"]
    mount, = container["Mounts"]
    require(container["Name"].removeprefix("/") == name
            and container["Image"].removeprefix("sha256:") == image.removeprefix("sha256:"),
            "Fixture name or image differs")
    require((container["Config"]["Labels"] or {}).get("homelab.rustfs.rehearsal") == "true",
            "Container lacks the rehearsal label")
    require(state["Running"] and type(state["Pid"]) is int and state["Pid"] > 1, "Fixture is not running")
    require(host["NetworkMode"] == "none" and not host["PortBindings"] and not host["PublishAllPorts"]
            and not host["Privileged"], "Fixture must run without a published network or privileges")
    require(mount["Type"] == "bind" and mount["Destination"] == "/data"
            and Path(mount["Source"]) == root / "data", "Fixture must mount only its dedicated data directory")
    return container["Id"], state["Pid"], state["StartedAt"]


def private_network():
    names = [row.split(":")[0].strip() for row in Path("/proc/net/dev").read_text().splitlines()[2:]]
    require("lo" in names, "Fixture network lacks loopback")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as handle:
        for name in names:
            request = struct.pack("16s", name.encode()) + bytes(24)
            flags = struct.unpack_from("H", fcntl.ioctl(handle.fileno(), 0x8913, request), 16)[0]
            require(name == "lo" or not flags & 1, "Fixture has an enabled non-loopback interface")
    ipv4 = Path("/proc/net/route").read_text().splitlines()[1:]
    ipv6_path = Path("/proc/net/ipv6_route")
    ipv6 = ipv6_path.read_text().splitlines() if ipv6_path.exists() else []
    require(all(line.split()[0] == "lo" for line in ipv4) and all(line.split()[-1] == "lo" for line in ipv6),
            "Fixture has a non-loopback route")


@contextmanager
def fixture_namespace(docker, name, root, image):
    fingerprint = inspect_fixture(docker, name, root, image)
    with open("/proc/self/ns/net", "rb") as original, open(f"/proc/{fingerprint[1]}/ns/net", "rb") as isolated:
        require(os.fstat(original.fileno()).st_ino != os.fstat(isolated.fileno()).st_ino,
                "Fixture uses the host network namespace")
        require(inspect_fixture(docker, name, root, image) == fingerprint, "Fixture changed during inspection")
        os.setns(isolated.fileno(), os.CLONE_NEWNET)
        try:
            private_network()
            yield
        finally:
            os.setns(original.fileno(), os.CLONE_NEWNET)
    require(inspect_fixture(docker, name, root, image) == fingerprint, "Fixture changed during verification")


def root_and_credentials(path):
    require(path.is_absolute() and path.resolve() == path and path.is_dir(), "Use an absolute real fixture path")
    require(re.fullmatch(r"@rustfs-native-rehearsal\.[A-Za-z0-9]{8}", path.name),
            "Use a dedicated rehearsal directory")
    root = path.stat()
    require(root.st_uid == 0 and stat.S_IMODE(root.st_mode) == 0o700, "Fixture directory must be private to root")
    data = path / "data"
    require(data.is_dir() and data.resolve() == data, "Fixture data directory must be a real directory")
    credentials = path / "verification-auth.json"
    with os.fdopen(os.open(credentials, os.O_RDONLY | os.O_NOFOLLOW), "r", encoding="utf-8") as stream:
        status = os.fstat(stream.fileno())
        require(stat.S_ISREG(status.st_mode) and status.st_uid == 0 and stat.S_IMODE(status.st_mode) == 0o600
                and status.st_size <= 8192, "Verification credentials must be a private root-owned file")
        auth = json.load(stream)
    require(all(isinstance(auth.get(key), str) and auth[key] for key in ("access_key", "secret_key")),
            "Verification credentials are incomplete")
    return auth


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--copy-root", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--mapping", type=Path, action="append", required=True)
    parser.add_argument("--expected-inventory", type=Path, required=True)
    parser.add_argument("--docker", default="/var/packages/ContainerManager/target/usr/bin/docker")
    parser.add_argument("--seconds", type=int, required=True, help="Maximum verification duration")
    arguments = parser.parse_args()
    require(os.geteuid() == 0 and hasattr(os, "setns"), "Root and Python with Linux namespace support are required")
    require(0 < arguments.seconds <= 3600, "Verification duration must be 1 to 3600 seconds")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", arguments.image_id), "Use the immutable candidate image ID")
    auth = root_and_credentials(arguments.copy_root)
    expected = load_mappings(arguments.mapping)
    summary = json.loads(arguments.expected_inventory.read_text(encoding="utf-8"))
    require(all(summary.get(key) == value for key, value in inventory(expected).items()),
            "Sealed mappings do not match the approved inventory")
    name = f"rustfs-rehearsal-{arguments.copy_root.suffix.removeprefix('.')}"
    deadline = time.monotonic() + arguments.seconds

    def checkpoint():
        require(time.monotonic() < deadline, "Verification window elapsed")

    import boto3  # pylint: disable=import-outside-toplevel
    from botocore.config import Config  # pylint: disable=import-outside-toplevel
    from botocore.exceptions import BotoCoreError, ClientError  # pylint: disable=import-outside-toplevel

    try:
        with fixture_namespace(arguments.docker, name, arguments.copy_root, arguments.image_id):
            server = boto3.client(
                "s3", endpoint_url="http://127.0.0.1:9000", region_name="us-east-1",
                aws_access_key_id=auth["access_key"], aws_secret_access_key=auth["secret_key"],
                config=Config(s3={"addressing_style": "path"}, proxies={}, retries={"total_max_attempts": 1},
                              connect_timeout=3, read_timeout=10, request_checksum_calculation="when_required",
                              response_checksum_validation="when_required"),
            )
            receipt = examine(server, expected, checkpoint)
    except (BotoCoreError, ClientError) as error:
        raise ValueError(f"S3 verification failed ({type(error).__name__})") from None
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from rustfs_rehearsal import examine, inspect_fixture, inventory, load_mappings


def version(key, data, *, version_id=None, latest=True, bucket="fixture"):
    return {"bucket": bucket, "key": key, "target_version": version_id, "kind": "Version",
            "latest": latest, "size": len(data), "etag": f"etag-{key}", "sha256": sha256(data).hexdigest()}


class FixtureServer:
    def __init__(self, rows, payloads):
        self.rows = rows
        self.payloads = payloads
        self.requests = []

    def list_buckets(self):
        return {"Buckets": [{"Name": name} for name in sorted({row["bucket"] for row in self.rows})]}

    def get_paginator(self, name):
        assert name == "list_object_versions"
        return self

    def paginate(self, Bucket):
        for row in self.rows:
            if row["bucket"] != Bucket:
                continue
            version_id = row["target_version"]
            item = {"Key": row["key"], "VersionId": version_id or "null", "IsLatest": row["latest"]}
            if row["kind"] == "DeleteMarker":
                yield {"DeleteMarkers": [item]}
            else:
                item.update(Size=row["size"], ETag=f'"{row["etag"]}"')
                yield {"Versions": [item]}

    def get_object(self, Bucket, Key, **kwargs):
        self.requests.append((Bucket, Key, kwargs))
        record = (Bucket, Key, kwargs.get("VersionId"))
        payload = self.payloads[record]
        info = {"ContentLength": len(payload), "ETag": f'"etag-{Key}"', "Body": BytesIO(payload)}
        if record[2] is not None:
            info["VersionId"] = record[2]
        return info


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.history = version("record", b"old", version_id="first", latest=False)
        self.marker = {"bucket": "fixture", "key": "record", "target_version": "deleted",
                       "kind": "DeleteMarker", "latest": True, "size": 0}
        self.plain = version("daily", b"new-day", bucket="unversioned")
        self.rows = [self.history, self.marker, self.plain]
        self.payloads = {("fixture", "record", "first"): b"old", ("unversioned", "daily", None): b"new-day"}

    def write_map(self, folder, rows):
        directory = self.root / folder
        directory.mkdir()
        path = directory / "version-map.jsonl"
        data = "".join(json.dumps(row) + "\n" for row in rows).encode()
        path.write_bytes(data)
        (directory / "SHA256SUMS").write_text(f"{sha256(data).hexdigest()}  {path.name}\n")
        return path

    def test_read_versions_and_current_objects_from_two_sealed_maps(self):
        expected = load_mappings([self.write_map("history", self.rows[:2]), self.write_map("daily", self.rows[2:])])
        self.assertEqual(inventory(expected), {"buckets_expected": 2, "target_identities_expected": 3,
                                              "current_keys_expected": 1, "target_payload_bytes_expected": 10})
        server = FixtureServer(self.rows, self.payloads)
        receipt = examine(server, expected, lambda: None)
        self.assertEqual(receipt["payload_bytes_verified"], 10)
        self.assertEqual(receipt["delete_markers_verified"], 1)
        self.assertEqual(server.requests, [("fixture", "record", {"VersionId": "first"}), ("unversioned", "daily", {})])

    def test_historical_null_versions_are_read_explicitly(self):
        history = version("record", b"legacy", version_id="null", latest=False)
        previous = version("switched", b"before-versioning", latest=False)
        current = version("switched", b"versioned", version_id="newer")
        rows = [*self.rows, history, previous, current]
        expected = load_mappings([self.write_map("mixed", rows)])
        server = FixtureServer(rows, {
            **self.payloads,
            ("fixture", "record", "null"): b"legacy",
            ("fixture", "switched", "null"): b"before-versioning",
            ("fixture", "switched", "newer"): b"versioned",
        })

        receipt = examine(server, expected, lambda: None)

        self.assertEqual(receipt["payloads_verified"], 5)
        self.assertEqual(receipt["delete_markers_verified"], 1)
        self.assertIn(("fixture", "record", {"VersionId": "null"}), server.requests)
        self.assertIn(("fixture", "switched", {"VersionId": "null"}), server.requests)
        self.assertIn(("fixture", "switched", {"VersionId": "newer"}), server.requests)
        self.assertIn(("unversioned", "daily", {}), server.requests)

    def test_changed_sealed_map_is_refused(self):
        path = self.write_map("tampered", [self.history])
        path.write_text(path.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "checksum"):
            load_mappings([path])

    def test_duplicate_mapped_versions_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Duplicate target"):
            load_mappings([self.write_map("a", [self.history]), self.write_map("b", [self.history])])

    def test_extra_listed_version_is_refused_before_get(self):
        expected = load_mappings([self.write_map("sealed", self.rows)])
        records = [*self.rows, version("extra", b"a", latest=False)]
        server = FixtureServer(records, self.payloads)
        with self.assertRaisesRegex(ValueError, "extra=1"):
            examine(server, expected, lambda: None)
        self.assertFalse(server.requests)

    def test_correct_length_wrong_payload_is_refused(self):
        expected = load_mappings([self.write_map("sealed", self.rows)])
        server = FixtureServer(self.rows, {**self.payloads, ("fixture", "record", "first"): b"bad"})
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            examine(server, expected, lambda: None)


class IsolationTest(unittest.TestCase):
    def test_only_the_named_copy_and_unpublished_candidate_are_admitted(self):
        root = Path("/volume1/@rustfs-native-rehearsal.abcdef00")
        name = "rustfs-rehearsal-abcdef00"
        image = "sha256:" + "a" * 64
        valid = {"Name": "/" + name, "Image": image, "Id": "isolated",
                 "Config": {"Labels": {"homelab.rustfs.rehearsal": "true"}},
                 "State": {"Running": True, "Pid": 100, "StartedAt": "today"},
                 "HostConfig": {"NetworkMode": "none", "PortBindings": {}, "PublishAllPorts": False,
                                "Privileged": False},
                 "Mounts": [{"Type": "bind", "Destination": "/data", "Source": str(root / "data")}]}

        def inspect(candidate):
            completed = CompletedProcess([], 0, stdout=json.dumps([candidate]))
            with patch("rustfs_rehearsal.subprocess.run", return_value=completed):
                return inspect_fixture("/usr/bin/docker", name, root, image)

        self.assertEqual(inspect(valid), ("isolated", 100, "today"))
        for override in ({"NetworkMode": "host"}, {"PublishAllPorts": True},
                         {"PortBindings": {"9000/tcp": [{"HostPort": "9000"}]}},
                         {"Privileged": True}):
            with self.subTest(override=override), self.assertRaisesRegex(ValueError, "without a published network"):
                inspect({**valid, "HostConfig": {**valid["HostConfig"], **override}})
        with self.assertRaisesRegex(ValueError, "dedicated data directory"):
            inspect({**valid, "Mounts": [{**valid["Mounts"][0], "Source": "/volume1/protected/data"}]})
        with self.assertRaisesRegex(ValueError, "image differs"):
            inspect({**valid, "Image": "sha256:" + "b" * 64})


if __name__ == "__main__":
    unittest.main()

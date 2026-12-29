"""Test the AppFlowy backup consistency and publication gates."""

from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import capture
import receive


WORKSPACE = str(UUID(int=10))
DOCUMENT = str(UUID(int=20))
PARENT = str(UUID(int=30))
SNAPSHOT = "2026-12-29T11:45:00+00:00"
OLD = datetime(2026, 12, 29, 11, 40, tzinfo=timezone.utc)


class S3Error(Exception):
    response = {"ResponseMetadata": {"HTTPStatusCode": 404}}


class S3Fixture:
    def __init__(self, found):
        self.found = found

    def head_object(self, Bucket, Key):
        length, modified = self.found.get(Key, (None, None))
        if length is None:
            raise S3Error
        return {"ContentLength": length, "ETag": '"abc"', "LastModified": modified}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.folder = capture.collab_key(WORKSPACE, WORKSPACE)
        self.file = f"{WORKSPACE}/{PARENT}/example"
        self.missing = [str(UUID(int=oid)) for oid in (1, 2, 3)]
        self.policy = missing_digest([capture.collab_key(WORKSPACE, oid) for oid in self.missing])
        self.references = {
            "captured_at": SNAPSHOT,
            "collabs": [[WORKSPACE, WORKSPACE], *([WORKSPACE, oid] for oid in self.missing)],
            "attachments": [[WORKSPACE, f"{PARENT}_example", 12]],
            "published": [],
        }

    def match(self, found, policy):
        return capture.matching_objects(self.references, S3Fixture(found), "fixture", S3Error, policy)

    def test_snapshot_requires_folder_and_all_unapproved_documents(self):
        found = {self.folder: (16, OLD), self.file: (12, OLD)}
        matched, missing = self.match(found, self.policy)
        self.assertEqual(set(matched), {self.folder, self.file})
        self.assertEqual(len(missing), 3)
        with self.assertRaisesRegex(capture.BackupError, "unexpected offloaded"):
            self.match(found, None)
        with self.assertRaisesRegex(capture.BackupError, "required object is absent"):
            self.match({self.file: (12, OLD)}, self.policy)

    def test_rejects_object_newer_than_database_snapshot(self):
        found = {
            self.folder: (16, datetime.fromisoformat(SNAPSHOT)),
            self.file: (12, OLD),
        }
        with self.assertRaisesRegex(capture.BackupError, "changed too close"):
            self.match(found, self.policy)


def missing_digest(keys):
    return hashlib.sha256(("\n".join(sorted(keys)) + "\n").encode()).hexdigest()


def encoded(value):
    return json.dumps(value).encode()


class ReceiveTests(unittest.TestCase):
    def bundle(self):
        key = capture.collab_key(WORKSPACE, DOCUMENT)
        reference = f"{PARENT}_example"
        file_key = f"{WORKSPACE}/{PARENT}/example"
        objects = {
            "objects/object-000001.bin": b"stored test document bytes",
            "objects/object-000002.bin": b"stored test attachment",
        }
        manifest = [
            entry(key, objects, "object-000001.bin", "collab"),
            entry(file_key, objects, "object-000002.bin", "attachment"),
        ]
        files = {
            "checkpoint.json": encoded({
                "format": 1, "captured_at": SNAPSHOT, "objects": len(manifest),
                "object_bytes": sum(row["bytes"] for row in manifest), "approved_missing_collabs": [],
            }),
            "references.json": encoded({
                "captured_at": SNAPSHOT, "collabs": [[WORKSPACE, DOCUMENT]],
                "attachments": [[WORKSPACE, reference, manifest[1]["bytes"]]], "published": [],
            }),
            "database.dump": b"PGDMP test fixture",
            "objects/manifest.json": encoded(manifest),
            **objects,
        }
        files["SHA256SUMS"] = (
            "\n".join(f"{hashlib.sha256(data).hexdigest()}  {name}" for name, data in files.items()) + "\n"
        ).encode()
        return files

    def archive(self, files, extra=None):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name, data in files.items():
                member = tarfile.TarInfo(name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
            if extra:
                archive.addfile(extra)
        stream.seek(0)
        return stream

    def test_receiver_checks_offloaded_document_and_attachment(self):
        with tempfile.TemporaryDirectory() as folder, patch("receive.subprocess.run") as zstd:
            timestamp, objects, missing = receive.prepare(self.archive(self.bundle()), Path(folder), None)
            self.assertEqual(timestamp.isoformat(), SNAPSHOT)
            self.assertEqual((objects, missing), (2, 0))
            command = zstd.call_args.args[0]
            self.assertEqual(command[:3], ["zstd", "-qt", "--"])
            self.assertEqual(Path(command[3]).name, "object-000001.bin")

    def test_receiver_rejects_modified_payload_before_publish(self):
        files = self.bundle()
        files["objects/object-000002.bin"] = b"damaged"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(receive.BackupError, "archive checksum"):
                receive.prepare(self.archive(files), Path(folder), None)

    def test_receiver_rejects_unexpected_archive_member(self):
        link = tarfile.TarInfo("objects/object-000003.bin")
        link.type = tarfile.SYMTYPE
        link.linkname = "fixture-not-a-payload"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(receive.BackupError, "non-regular"):
                receive.prepare(self.archive(self.bundle(), link), Path(folder), None)


def entry(key, objects, file, kind):
    payload = objects[f"objects/{file}"]
    return {
        "key": key, "file": file, "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(), "kinds": [kind],
    }


if __name__ == "__main__":
    unittest.main()

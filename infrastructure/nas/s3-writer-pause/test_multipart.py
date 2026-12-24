import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

import minio_multipart
import rustfs_multipart


class MinioInventoryTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.drive = Path(scratch.name)
        metadata = self.drive / ".minio.sys"
        self.multipart = metadata / "multipart"
        self.multipart.mkdir(parents=True)
        (metadata / "format.json").write_text("fixture")

    def inventory(self):
        with patch.object(minio_multipart, "roots", return_value=([self.drive], {"current"})):
            return minio_multipart.inventory()

    def test_empty_hash_directory_is_clear(self):
        (self.multipart / ("0" * 64)).mkdir()
        result = self.inventory()
        self.assertTrue(result["clear"])
        self.assertEqual(result["upload_directory_copies"], 0)

    def test_pending_upload_is_blocking_even_without_complete_metadata(self):
        namespace = self.multipart / ("0" * 64)
        pending = namespace / "11111111-1111-1111-1111-111111111111x1723"
        known = namespace / "22222222-2222-2222-2222-222222222222"
        pending.mkdir(parents=True)
        known.mkdir()
        (known / "xl.meta").write_text("fixture")
        result = self.inventory()
        self.assertTrue(result["complete"])
        self.assertFalse(result["clear"])
        self.assertEqual(result["upload_directory_copies"], 2)
        self.assertEqual(result["metadata_file_copies"], 1)

    def test_unrecognized_or_symlinked_namespace_is_incomplete(self):
        (self.multipart / ("0" * 64)).symlink_to(self.drive)
        (self.multipart / "unexpected").mkdir()
        result = self.inventory()
        self.assertFalse(result["complete"])
        self.assertFalse(result["clear"])
        self.assertEqual(result["unexpected_entries"], 2)

    def test_topology_change_and_expired_sample_are_refused(self):
        with patch.object(
            minio_multipart, "roots", side_effect=[([self.drive], {"before"}), ([self.drive], {"after"})],
        ):
            with self.assertRaisesRegex(minio_multipart.ObservationError, "topology changed"):
                minio_multipart.inventory()
        with self.assertRaisesRegex(minio_multipart.ObservationError, "observation bound"):
            minio_multipart.scan_drive(self.drive, time.monotonic() - 1)

    def test_stopped_witness_requires_a_graceful_exit(self):
        name = minio_multipart.NODES[0]
        fields = [
            "/" + name, "a" * 64, minio_multipart.IMAGE, "0",
            "2026-01-01T08:00:00Z", "unhealthy", "exited", "2026-01-01T08:00:01Z", "0", "false",
        ]
        self.assertEqual(minio_multipart.checked_node(fields, name, False)[1], "0")
        for index, value in ((3, "321"), (6, "running"), (8, "137"), (9, "true")):
            changed = fields.copy()
            changed[index] = value
            with self.subTest(index=index):
                with self.assertRaises(minio_multipart.ObservationError):
                    minio_multipart.checked_node(changed, name, False)


class RustfsInventoryTest(unittest.TestCase):
    bucket = "fixture-bucket"

    def page(self, upload=None, **fields):
        page = {"Bucket": self.bucket, "IsTruncated": False}
        if upload:
            page["Uploads"] = [{"Key": "same-key", "UploadId": upload}]
        page.update(fields)
        return page

    def test_pagination_preserves_distinct_uploads_on_the_same_key(self):
        client = Mock()
        client.list_multipart_uploads.side_effect = [
            self.page("upload-a", IsTruncated=True, NextKeyMarker="same-key", NextUploadIdMarker="upload-a"),
            self.page("upload-b"),
        ]
        result = rustfs_multipart.check(client, [self.bucket], 1)
        self.assertTrue(result["complete"])
        self.assertFalse(result["clear"])
        self.assertEqual(result["active_uploads"], 2)
        client.list_multipart_uploads.assert_called_with(
            Bucket=self.bucket, MaxUploads=1, KeyMarker="same-key", UploadIdMarker="upload-a",
        )

    def test_empty_response_is_clear(self):
        client = Mock()
        client.list_multipart_uploads.return_value = self.page()
        self.assertTrue(rustfs_multipart.check(client, [self.bucket], 1)["clear"])

    def test_incomplete_duplicate_and_filtered_pages_are_refused(self):
        first = self.page("upload-a", IsTruncated=True, NextKeyMarker="same-key", NextUploadIdMarker="upload-a")
        cases = [
            [self.page("upload-a", IsTruncated=True, NextKeyMarker="same-key")],
            [first, self.page("upload-b", IsTruncated=True, NextKeyMarker="same-key", NextUploadIdMarker="upload-a")],
            [first, self.page("upload-a")],
            [first, self.page()],
            [self.page(Delimiter="/")],
            [self.page(Bucket="other-bucket")],
        ]
        for pages in cases:
            with self.subTest(pages=pages):
                client = Mock()
                client.list_multipart_uploads.side_effect = pages
                result = rustfs_multipart.check(client, [self.bucket], 1)
                self.assertFalse(result["complete"])
                self.assertFalse(result["clear"])
                self.assertIsNone(result["active_uploads"])

    def test_denied_bucket_blocks_the_entire_scope(self):
        client = Mock()
        client.list_multipart_uploads.side_effect = [
            self.page(),
            ClientError({"ResponseMetadata": {"HTTPStatusCode": 403}}, "ListMultipartUploads"),
        ]
        result = rustfs_multipart.check(client, [self.bucket, "second-bucket"], 1)
        self.assertFalse(result["complete"])
        self.assertIsNone(result["active_uploads"])
        self.assertEqual(result["scopes"][1]["http_status"], 403)

    def test_scope_file_must_match_reviewed_digest_and_have_unique_names(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "buckets"
            path.write_text(self.bucket + "\n")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(rustfs_multipart.load_buckets(path, digest), [self.bucket])
            path.write_text(self.bucket + "\n" + self.bucket + "\n")
            with self.assertRaisesRegex(rustfs_multipart.IncompleteInventory, "reviewed digest"):
                rustfs_multipart.load_buckets(path, digest)
            with self.assertRaisesRegex(rustfs_multipart.IncompleteInventory, "unique valid names"):
                rustfs_multipart.load_buckets(path, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_tls_verification_stays_on_with_an_empty_ca_setting(self):
        with patch.dict(os.environ, {"AWS_CA_BUNDLE": ""}), patch("boto3.session.Session") as session:
            rustfs_multipart.client_for("https://rustfs.example", "home")
            self.assertIs(session.return_value.client.call_args.kwargs["verify"], True)
        with patch.dict(os.environ, {"AWS_CA_BUNDLE": "/trusted/lab.pem"}), patch("boto3.session.Session") as session:
            rustfs_multipart.client_for("https://rustfs.example", "home")
            self.assertEqual(session.return_value.client.call_args.kwargs["verify"], "/trusted/lab.pem")


if __name__ == "__main__":
    unittest.main()

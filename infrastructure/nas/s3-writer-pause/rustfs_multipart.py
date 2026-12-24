#!/usr/bin/env python3
"""Read-only RustFS target multipart-upload inventory for the supplied bucket scope."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


MAX_PAGES = 10000
BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


class IncompleteInventory(ValueError):
    pass


def inventory(client, bucket, page_size):
    """Return unique active upload identities. Both raw cursor fields are required."""
    uploads = set()
    cursors = set()
    params = {"Bucket": bucket, "MaxUploads": page_size}
    for page_number in range(1, MAX_PAGES + 1):
        page = client.list_multipart_uploads(**params)
        if page.get("Bucket") != bucket or any(page.get(field) for field in ("Prefix", "Delimiter", "CommonPrefixes")):
            raise IncompleteInventory("wrong bucket or filtered listing")
        rows = page.get("Uploads", [])
        if not isinstance(rows, list) or len(rows) > page_size or (page_number > 1 and not rows):
            raise IncompleteInventory("unexpected listing page shape")
        for row in rows:
            identity = row.get("Key"), row.get("UploadId")
            if any(not isinstance(value, str) or not value for value in identity):
                raise IncompleteInventory("missing object key or upload ID")
            if identity in uploads:
                raise IncompleteInventory("duplicate multipart upload record")
            uploads.add(identity)
        truncated = page.get("IsTruncated")
        if truncated is False:
            return uploads, page_number
        if truncated is not True or not rows:
            raise IncompleteInventory("missing or inconsistent truncation indicator")
        cursor = page.get("NextKeyMarker"), page.get("NextUploadIdMarker")
        if any(not isinstance(value, str) or not value for value in cursor) or cursor in cursors:
            raise IncompleteInventory("missing or repeated multipart continuation cursor")
        cursors.add(cursor)
        params["KeyMarker"], params["UploadIdMarker"] = cursor
    raise IncompleteInventory("multipart listing page limit exceeded")


def check(client, buckets, page_size):
    if not 1 <= page_size <= 1000:
        raise IncompleteInventory("page size out of range")
    counts = []
    for bucket_index, bucket in enumerate(buckets, 1):
        try:
            uploads, pages = inventory(client, bucket, page_size)
            counts.append({"scope_index": bucket_index, "active_uploads": len(uploads), "pages": pages})
        except ClientError as error:
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            counts.append({"scope_index": bucket_index, "error": "S3 request rejected", "http_status": status})
        except (IncompleteInventory, BotoCoreError, AttributeError, TypeError) as error:
            message = str(error) if isinstance(error, IncompleteInventory) else type(error).__name__
            counts.append({"scope_index": bucket_index, "error": message})
    complete = all("active_uploads" in result for result in counts)
    total = sum(result["active_uploads"] for result in counts) if complete else None
    return {"complete": complete, "clear": complete and total == 0, "active_uploads": total, "scopes": counts}


def load_buckets(path, expected_digest):
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != expected_digest:
        raise IncompleteInventory("bucket list does not match its reviewed digest")
    buckets = source.decode("utf-8").splitlines()
    if not buckets or len(set(buckets)) != len(buckets) or any(not BUCKET_NAME.fullmatch(bucket) for bucket in buckets):
        raise IncompleteInventory("bucket list must contain unique valid names")
    return buckets


def client_for(endpoint, region):
    origin = urlsplit(endpoint)
    if (
        not origin.hostname or origin.username is not None or origin.password is not None
        or origin.path not in ("", "/") or origin.query or origin.fragment
    ):
        raise ValueError("expected a bare S3 endpoint origin")
    if origin.scheme != "https":
        raise ValueError("S3 endpoint requires verified HTTPS")
    os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
    # Botocore treats an empty CA bundle setting as disabled verification.
    ca_bundle = os.environ.get("AWS_CA_BUNDLE") or True
    return boto3.session.Session().client(
        "s3", endpoint_url=endpoint, region_name=region, verify=ca_bundle,
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "path"},
            connect_timeout=5, read_timeout=10, retries={"total_max_attempts": 2},
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--bucket-file", required=True, type=Path)
    parser.add_argument("--bucket-file-sha256", required=True)
    parser.add_argument("--page-size", type=int, default=1000)
    options = parser.parse_args()
    try:
        buckets = load_buckets(options.bucket_file, options.bucket_file_sha256)
        result = check(client_for(options.endpoint, options.region), buckets, options.page_size)
    except (OSError, ValueError, BotoCoreError) as error:
        message = str(error) if isinstance(error, IncompleteInventory) else type(error).__name__
        result = {"complete": False, "clear": False, "error": message}
    print(json.dumps(result))
    return 0 if result["clear"] else 1 if result["complete"] else 2


if __name__ == "__main__":
    sys.exit(main())

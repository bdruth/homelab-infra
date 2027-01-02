"""Replay a sealed S3 inventory into an isolated, empty set of target buckets."""

import contextlib
from collections import defaultdict
from datetime import datetime
from hashlib import file_digest, sha256
import json
import os
import re
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET

from rustfs_rehearsal import private_network

HEADERS = (
    "ContentType", "ContentEncoding", "ContentDisposition", "ContentLanguage",
    "CacheControl", "Expires", "WebsiteRedirectLocation", "Metadata",
)


def versions(s3, bucket, checkpoint, *, grouped_by_type=False):
    """Use XML order because the SDK groups versions and delete markers separately."""
    raw = []
    event = "after-call.s3.ListObjectVersions"

    def capture(http_response, **kwargs):
        raw.append(http_response.content)

    s3.meta.events.register(event, capture)
    records = defaultdict(list)
    seen_cursors = set()
    seen_versions = set()
    request = {"Bucket": bucket, "EncodingType": "url", "MaxKeys": 1000}
    try:
        while True:
            checkpoint()
            response = s3.list_object_versions(**request)
            root = ET.fromstring(raw.pop())
            if root.findtext("{*}EncodingType") != "url":
                raise ValueError("Unexpected key encoding")
            for entry in root:
                kind = entry.tag.rsplit("}", 1)[-1]
                if kind not in ("Version", "DeleteMarker"):
                    continue
                encoded_key = entry.findtext("{*}Key")
                latest = entry.findtext("{*}IsLatest")
                size = int(entry.findtext("{*}Size", "0"))
                etag = entry.findtext("{*}ETag") or None
                if not encoded_key or latest not in ("true", "false") or size < 0:
                    raise ValueError("Incomplete object version inventory")
                if (kind == "Version" and etag is None) or (kind == "DeleteMarker" and (size or etag)):
                    raise ValueError("Invalid object version metadata")
                key = urllib.parse.unquote_plus(encoded_key, errors="strict")
                version = entry.findtext("{*}VersionId")
                identity = (key, version or "null")
                if identity in seen_versions:
                    raise ValueError("Object version appeared more than once")
                seen_versions.add(identity)
                records[key].append({
                    "kind": kind,
                    "version": version,
                    "latest": latest == "true",
                    "size": size,
                    "etag": etag,
                    "modified": entry.findtext("{*}LastModified"),
                    "storage": entry.findtext("{*}StorageClass"),
                })
            truncated = root.findtext("{*}IsTruncated", "false") == "true"
            if bool(response.get("IsTruncated")) != truncated:
                raise ValueError("ListObjectVersions truncation status differs from XML")
            if not truncated:
                break
            raw_key = root.findtext("{*}NextKeyMarker")
            if not raw_key:
                raise ValueError("Truncated version listing omitted next key marker")
            cursor = (urllib.parse.unquote_plus(raw_key, errors="strict"), root.findtext("{*}NextVersionIdMarker"))
            if cursor in seen_cursors:
                raise ValueError("ListObjectVersions repeated its continuation cursor")
            seen_cursors.add(cursor)
            request["KeyMarker"] = cursor[0]
            request.pop("VersionIdMarker", None)
            if cursor[1]:
                request["VersionIdMarker"] = cursor[1]
    finally:
        s3.meta.events.unregister(event, capture)
    for history in records.values():
        if grouped_by_type:
            # RustFS emits delete markers and object versions in separate blocks.
            stamps = [datetime.fromisoformat(row["modified"]) for row in history]
            if len(set(stamps)) != len(stamps):
                raise ValueError("Destination version timestamps are ambiguous")
            history.sort(key=lambda row: datetime.fromisoformat(row["modified"]), reverse=True)
        if not history[0]["latest"] or any(row["latest"] for row in history[1:]):
            raise ValueError("Inconsistent latest version ordering")
    return records


def args_for(bucket, key, version):
    data = {"Bucket": bucket, "Key": key}
    if version and version != "null":
        data["VersionId"] = version
    return data


def sha256_stream(body, checkpoint, copy_to=None):
    digest = sha256()
    length = 0
    for block in iter(lambda: body.read(1024 * 1024), b""):
        checkpoint()
        digest.update(block)
        length += len(block)
        if copy_to is not None:
            copy_to.write(block)
    return digest.hexdigest(), length


def part_layout(source, address, row, checkpoint):
    match = re.fullmatch(r'"?[a-fA-F0-9]{32}-([1-9][0-9]*)"?', row["etag"] or "")
    if match is None:
        return []
    count = int(match[1])
    parts = []
    for number in range(1, count + 1):
        checkpoint()
        parts.append(source.head_object(**address, PartNumber=number)["ContentLength"])
    if sum(parts) != row["size"] or len(parts) != count or any(size <= 0 for size in parts):
        raise ValueError("Could not establish original multipart layout")
    if max(parts) > 64 * 1024 * 1024:
        raise ValueError("Multipart part exceeds this rehearsal's bounded RAM layout")
    return parts


def upload(target, address, file, size, metadata, parts, checkpoint):
    checkpoint()
    if not parts:
        return target.put_object(**address, Body=file, ContentLength=size, **metadata)
    upload_id = target.create_multipart_upload(**address, **metadata)["UploadId"]
    finished = []
    try:
        for number, part_size in enumerate(parts, 1):
            checkpoint()
            data = file.read(part_size)
            if len(data) != part_size:
                raise ValueError("Multipart input truncated")
            response = target.upload_part(**address, UploadId=upload_id, PartNumber=number,
                                          Body=data, ContentLength=part_size)
            finished.append({"PartNumber": number, "ETag": response["ETag"]})
        checkpoint()
        return target.complete_multipart_upload(**address, UploadId=upload_id,
                                                MultipartUpload={"Parts": finished})
    except (Exception, KeyboardInterrupt):
        target.abort_multipart_upload(**address, UploadId=upload_id)
        raise


def copy_version(source, target, bucket, key, row, scratch, checkpoint):
    checkpoint()
    read_address = args_for(bucket, key, row["version"])
    if row["version"] == "null" and not row["latest"]:
        read_address["VersionId"] = "null"
    write_address = args_for(bucket, key, None)
    if row["kind"] == "DeleteMarker":
        removed = target.delete_object(**write_address)
        if not removed.get("DeleteMarker") or not removed.get("VersionId"):
            raise ValueError("Target did not create a versioned delete marker")
        return {"target_version": removed["VersionId"]}

    parts = part_layout(source, read_address, row, checkpoint)
    tags = source.get_object_tagging(**read_address)["TagSet"]
    checkpoint()
    response = source.get_object(**read_address)
    with contextlib.closing(response["Body"]) as body, tempfile.TemporaryFile(dir=scratch) as payload:
        wanted = (row["version"] or "null", row["size"], row["etag"])
        observed = (response.get("VersionId") or "null", response["ContentLength"], response["ETag"])
        if observed != wanted:
            raise ValueError("Source version, length, or ETag differs from inventory")
        fields = {name: response[name] for name in HEADERS if name in response}
        if row["storage"] not in (None, "STANDARD"):
            fields["StorageClass"] = row["storage"]
        if tags:
            fields["Tagging"] = urllib.parse.urlencode([(tag["Key"], tag["Value"]) for tag in tags])
        digest, length = sha256_stream(body, checkpoint, payload)
        if length != row["size"]:
            raise ValueError("Source body length differs from inventory")
        payload.seek(0)
        uploaded = upload(target, write_address, payload, length, fields, parts, checkpoint)

    target_version = uploaded.get("VersionId")
    address = args_for(bucket, key, target_version)
    checkpoint()
    recovered = target.get_object(**address)
    with contextlib.closing(recovered["Body"]) as body:
        if sha256_stream(body, checkpoint) != (digest, length):
            raise ValueError("Read-back digest or length differs")
    if (recovered.get("VersionId") or "null", recovered["ETag"]) != (target_version or "null", row["etag"]):
        raise ValueError("Read-back version or ETag differs")
    if any(recovered.get(name) != value for name, value in fields.items() if name != "Tagging"):
        raise ValueError("Read-back object headers differ")
    actual_tags = target.get_object_tagging(**address)["TagSet"]
    if sorted((tag["Key"], tag["Value"]) for tag in tags) != sorted(
            (tag["Key"], tag["Value"]) for tag in actual_tags):
        raise ValueError("Read-back object tags differ")
    return {"target_version": target_version, "sha256": digest, "parts": len(parts)}


def plan_replay(source, buckets, checkpoint, *, grouped_by_type=False):
    """Read the selected fixture buckets before touching the destination."""
    buckets = tuple(buckets)
    if not buckets or len(set(buckets)) != len(buckets):
        raise ValueError("Supply distinct source buckets")
    plan = {}
    for bucket in buckets:
        checkpoint()
        mode = source.get_bucket_versioning(Bucket=bucket).get("Status")
        if mode not in (None, "Enabled"):
            raise ValueError("Unsupported source versioning mode")
        records = versions(source, bucket, checkpoint, grouped_by_type=grouped_by_type)
        for history in records.values():
            if mode == "Enabled" and any(row["version"] in (None, "") for row in history):
                raise ValueError("Versioned source omitted an object version ID")
            if mode is None and (
                len(history) != 1 or history[0]["kind"] != "Version"
                or history[0]["version"] not in (None, "null")
            ):
                raise ValueError("Unexpected history in an unversioned source bucket")
        plan[bucket] = {"mode": mode, "records": records}
    return plan


def target_inventory(target, buckets, checkpoint):
    checkpoint()
    listed = {entry["Name"] for entry in target.list_buckets()["Buckets"]}
    if listed != set(buckets):
        raise ValueError("Target buckets differ from the reviewed inventory")
    return {
        bucket: {
            "mode": target.get_bucket_versioning(Bucket=bucket).get("Status"),
            "records": versions(target, bucket, checkpoint, grouped_by_type=True),
        }
        for bucket in sorted(listed)
    }


def version_metadata(row, version):
    return row["kind"], version or "null", row["etag"], row["size"], row["latest"]


def verify_visibility(target, bucket, mapped, checkpoint):
    for key, history in mapped.items():
        checkpoint()
        kind, version, etag, size, _ = history[0]
        try:
            current = target.head_object(Bucket=bucket, Key=key)
        except Exception as error:
            response = getattr(error, "response", {})
            if kind != "DeleteMarker" or response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                raise
        else:
            if kind == "DeleteMarker":
                raise ValueError("Latest delete marker failed to hide its object")
            if (current.get("VersionId") or "null", current["ETag"], current["ContentLength"]) != (version, etag, size):
                raise ValueError("Current object differs from the replayed latest version")


def replay(source, target, expected_source, directory, checkpoint, *, existing_buckets=(),
           source_grouped_by_type=False):
    """Replay newly created buckets inside a private network and publish a verified map."""
    private_network()
    buckets, existing = tuple(expected_source), set(existing_buckets)
    if existing.intersection(buckets):
        raise ValueError("Replay buckets overlap the retained target seed")
    if plan_replay(source, buckets, checkpoint, grouped_by_type=source_grouped_by_type) != expected_source:
        raise ValueError("Source inventory changed before replay")
    seed_before = target_inventory(target, existing, checkpoint)
    final_map = directory / "version-map.jsonl"
    partial_map = directory / "version-map.partial.jsonl"
    seal = directory / "SHA256SUMS"
    if any(os.path.lexists(path) for path in (final_map, seal)):
        raise ValueError("A replay map or seal was already published in this directory")

    totals = {"objects": 0, "delete_markers": 0, "multipart": 0, "bytes": 0}
    replayed = {}
    with partial_map.open("x", encoding="utf-8") as mapping:
        for bucket, planned in expected_source.items():
            checkpoint()
            mode, records = planned["mode"], planned["records"]
            target.create_bucket(Bucket=bucket)
            if mode == "Enabled":
                target.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": mode})
            mapped = defaultdict(list)
            for key, history in records.items():
                for row in reversed(history):
                    result = copy_version(source, target, bucket, key, row, directory, checkpoint)
                    marker = row["kind"] == "DeleteMarker"
                    version = result["target_version"] or "null"
                    if (mode == "Enabled") == (version == "null"):
                        raise ValueError("Destination returned an unexpected version identifier")
                    record = dict(row, bucket=bucket, key=key, **result)
                    mapping.write(json.dumps(record, sort_keys=True) + "\n")
                    mapped[key].insert(0, version_metadata(row, version))
                    totals["objects"] += not marker
                    totals["delete_markers"] += marker
                    totals["multipart"] += bool(result.get("parts"))
                    totals["bytes"] += row["size"]
            replayed[bucket] = mapped

        after = target_inventory(target, existing.union(buckets), checkpoint)
        if {bucket: after[bucket] for bucket in existing} != seed_before:
            raise ValueError("Retained target seed changed during replay")
        for bucket, mapped in replayed.items():
            reconstructed = {
                key: [version_metadata(row, row["version"]) for row in history]
                for key, history in after[bucket]["records"].items()
            }
            if mapped != reconstructed or after[bucket]["mode"] != expected_source[bucket]["mode"]:
                raise ValueError("Destination versioning, history, or latest flags differ")
            verify_visibility(target, bucket, mapped, checkpoint)
        if plan_replay(source, buckets, checkpoint, grouped_by_type=source_grouped_by_type) != expected_source:
            raise ValueError("Source inventory changed during replay")
        checkpoint()
        mapping.flush()
        os.fsync(mapping.fileno())
    with partial_map.open("rb") as stream:
        mapping_sha256 = file_digest(stream, "sha256").hexdigest()
    checkpoint()
    with seal.open("x", encoding="utf-8") as stream:
        stream.write(f"{mapping_sha256}  {final_map.name}\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.link(partial_map, final_map)
    partial_map.unlink()
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return totals

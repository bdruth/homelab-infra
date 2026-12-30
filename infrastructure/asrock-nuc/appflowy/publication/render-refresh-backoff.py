#!/usr/bin/env python3
"""Render bounded storage retries for the tested AppFlowy refresh script."""

import hashlib
import sys

MULTI = "b26e68590f05504e9992d994a9be62866abdb34a18c89c9611eddbcb52a3b0ff"
EXPECTED = "cdc6a97aacdd5f726b29181edb6f37a2f6af7b802b12dff18fae83e5b06e6d32"

REPLACEMENTS = (
    (
        b"\ndef require(ok, reason):",
        b'''
class ObjectStorageUnavailable(Exception):
    """The object store returned a temporary gateway error."""


def storage_retry_stamp():
    runtime = os.environ.get("RUNTIME_DIRECTORY")
    return Path(runtime) / "storage-unavailable" if runtime else None


def retry_ready():
    marker = storage_retry_stamp()
    if marker is None:
        return True
    try:
        age = time.time() - marker.stat().st_mtime
    except FileNotFoundError:
        return True
    return not 0 <= age < 90


def require(ok, reason):''',
    ),
    (
        b"    from botocore.config import Config\n",
        b"    from botocore.config import Config\n    from botocore.exceptions import ClientError\n",
    ),
    (
        b'    obj = client.get_object(Bucket=config["bucket"], Key=key)\n',
        b'''    try:
        obj = client.get_object(Bucket=config["bucket"], Key=key)
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status in (502, 503, 504):
            raise ObjectStorageUnavailable(status) from exc
        raise
''',
    ),
    (
        b'if __name__ == "__main__":\n    try:\n',
        b'''if __name__ == "__main__":
    if sys.argv[1:] == ["--retry-ready"]:
        try:
            sys.exit(0 if retry_ready() else 1)
        except OSError:
            print("Refresh failed: cannot check the storage retry marker", file=sys.stderr)
            sys.exit(255)
    try:
''',
    ),
    (
        b"    except Exception as exc:\n",
        b'''    except ObjectStorageUnavailable as exc:
        print("Refresh failed: object storage HTTP", exc.args[0], file=sys.stderr)
        marker = storage_retry_stamp()
        if marker is not None:
            try:
                marker.touch()
            except OSError:
                print("Refresh failed: cannot set the storage retry marker", file=sys.stderr)
        sys.exit(os.EX_TEMPFAIL)
    except Exception as exc:
''',
    ),
)


def main() -> None:
    source = sys.stdin.buffer.read()
    digest = hashlib.sha256(source).hexdigest()
    # The multi-page service already includes the bounded retry handling.
    # Continue to support the original single-page rollback source.
    if digest == MULTI:
        sys.stdout.buffer.write(source)
        return
    if digest != EXPECTED:
        raise SystemExit("AppFlowy refresh script has changed")
    for before, after in REPLACEMENTS:
        if source.count(before) != 1:
            raise SystemExit("Unexpected AppFlowy refresh script layout")
        source = source.replace(before, after)
    sys.stdout.buffer.write(source)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Rebuild the verified Hubitat Maker API archive with HTTPS restored."""

import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

ARCHIVE_SHA256 = "550d498cbc86250488103b4c8a5171304369d3ef9c9072a7916f9d260d5cc534"
REPAIRED_SHA256 = "1bdd9cc864548ea87c189378b60c49a7d475e6e4f4d4cea21d82c2241f1020af"
MEMBER = "package/lib/util_http.js"


def digest(path):
    with path.open("rb") as archive:
        return hashlib.file_digest(archive, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("repaired", type=Path)
    args = parser.parse_args()
    source = args.original.resolve(strict=True)
    destination = args.repaired
    patch = Path(__file__).with_name("hubitat-makerapi-https.patch").resolve(strict=True)
    if digest(source) != ARCHIVE_SHA256:
        parser.error("the original package checksum differs from the verified release")
    if destination.exists() or destination.is_symlink():
        parser.error("choose a new output path for the repaired package")

    with tempfile.TemporaryDirectory() as directory, tarfile.open(source, "r:gz") as archive:
        scratch = Path(directory)
        transport = scratch / "lib" / "util_http.js"
        transport.parent.mkdir()
        original = archive.extractfile(MEMBER)
        if original is None:
            raise ValueError(f"the archive is missing {MEMBER}")
        with original:
            transport.write_bytes(original.read())
        subprocess.run(["patch", "-p1", "-F", "0", "-f", "-i", str(patch)],
                       cwd=scratch, check=True)
        repaired_code = transport.read_bytes()
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
            output_path = Path(output.name)
            try:
                with gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0, compresslevel=6) as compressor:
                    with tarfile.open(fileobj=compressor, mode="w", format=tarfile.PAX_FORMAT) as repaired:
                        for member in archive:
                            if member.name == MEMBER:
                                member.size = len(repaired_code)
                                repaired.addfile(member, io.BytesIO(repaired_code))
                            else:
                                repaired.addfile(member, archive.extractfile(member) if member.isfile() else None)
                output.flush()
                if digest(output_path) != REPAIRED_SHA256:
                    raise ValueError("the rebuilt package checksum does not match")
                os.link(output_path, destination)
            finally:
                output_path.unlink()
    print(f"{REPAIRED_SHA256}  {destination}")


if __name__ == "__main__":
    main()

"""Build the DSM package that registers the AgentsView standby notification."""

import argparse
import gzip
import io
import struct
import tarfile
import zlib
from pathlib import Path


INFO = b"""package="HomelabAgentsViewNotices"
version="1.0.0-0001"
displayname="AgentsView standby notices"
description="Registers the desktop notification template for the AgentsView standby monitor."
maintainer="Homelab"
arch="noarch"
os_min_ver="7.0-40000"
thirdparty="yes"
startable="yes"
"""

MAILS = b"""[HomelabAgentsViewStandby]
Category: AgentsView Standby
Level: NOTIFICATION_WARN
Title: AgentsView standby
Target: desktop
Desktop: %REASON%
"""

LIFECYCLE = b"""#!/bin/sh
set -eu
marker="${SYNOPKG_PKGVAR:?}/started"
case "${1:-}" in
  start) : > "$marker" ;;
  stop) rm -f -- "$marker" ;;
  status) test -f "$marker" || exit 3 ;;
esac
"""


def png_chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def package_icon(size):
    """Draw a plain A for Package Center without requiring an artwork dependency."""
    pixels = bytearray()
    for row in range(size):
        pixels.append(0)
        y = (row + 0.5) / size
        for column in range(size):
            x = abs((column + 0.5) / size - 0.5)
            leg = 0.22 < y < 0.75 and abs(x - (y - 0.22) * 0.48) < 0.042
            bar = 0.54 < y < 0.62 and x < 0.17
            pixels.extend((244, 248, 250) if leg or bar else (26, 73, 84))
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(bytes(pixels)))
        + png_chunk(b"IEND", b"")
    )


def add_file(archive, name, data, mode=0o644):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    member.mode = mode
    archive.addfile(member, io.BytesIO(data))


def build(output):
    payload = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=payload, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            add_file(archive, "ui/texts/enu/mails", MAILS)

    with output.open("xb") as package:
        with tarfile.open(fileobj=package, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            add_file(archive, "INFO", INFO)
            add_file(archive, "package.tgz", payload.getvalue())
            add_file(archive, "conf/privilege", b'{"defaults":{"run-as":"package"}}\n')
            add_file(archive, "conf/resource", b'{"sysnotify":{"texts_dir":"ui/texts"}}\n')
            add_file(archive, "scripts/start-stop-status", LIFECYCLE, mode=0o755)
            add_file(archive, "PACKAGE_ICON.PNG", package_icon(64))
            add_file(archive, "PACKAGE_ICON_256.PNG", package_icon(256))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new .spk file to write")
    build(parser.parse_args().output)

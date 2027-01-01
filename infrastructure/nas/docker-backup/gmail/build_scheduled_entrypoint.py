"""Build a restart-safe scheduler from the verified GYB entrypoint."""
import argparse
from hashlib import sha256
from pathlib import Path

SOURCE_DIGEST = "6af7438e026e9dfafa351a0e510e9b5ca1233eff1d3d6618f09126be71a1ea2d"


BEFORE_BACKUP = """
calendar=/cutover/claim-regular-slot.sh
schedule_state=/cutover/schedule
if [ "$(TZ=America/Chicago date -d '2027-01-15 12:00 UTC' +%z)" != -0600 ] ||
   [ "$(TZ=America/Chicago date -d '2027-07-15 12:00 UTC' +%z)" != -0500 ]; then
    printf '%s\\n' 'Gmail backup scheduler requires America/Chicago timezone data' >&2
    exit 1
fi
report_sleep=no
active_child=

stop_scheduler() {
    if [ -n "$active_child" ]; then
        kill -TERM "$active_child" 2>/dev/null || :
        wait "$active_child" 2>/dev/null || :
    fi
    exit 143
}
trap stop_scheduler HUP INT TERM

while true; do
    now=$(date +%s) || exit 1
    decision=$(/bin/sh "$calendar" "$now" "$schedule_state") || exit 1
    case "$decision" in
        'claimed '*) ;;
        'wait '*)
            slot=${decision#wait }
            case "$slot" in ''|*[!0-9]*) exit 1 ;; esac
            remaining=$((slot - now))
            [ "$remaining" -gt 0 ] || exit 1
            if [ "$report_sleep" = yes ]; then
                echo "[gyb] sleeping $((remaining / 60)) minutes until next run"
                report_sleep=no
            fi
            if [ "$remaining" -gt 60 ]; then remaining=60; fi
            sleep "$remaining" &
            active_child=$!
            wait "$active_child" || exit 1
            active_child=
            continue
            ;;
        *) exit 1 ;;
    esac
"""
AFTER_BACKUP = """
    report_sleep=yes
done
"""
def build(original):
    if sha256(original).hexdigest() != SOURCE_DIGEST:
        raise ValueError("unrecognized GYB entrypoint")
    lines = original.decode().splitlines()
    if len(lines) != 30 or (
        lines[16].strip() != "while true; do" or "--action backup" not in lines[18]
        or lines[29].strip() != "done"
    ):
        raise ValueError("invalid verified GYB entrypoint layout")
    backup = "\n".join([
        lines[17],
        lines[18] + " <&0 &",
        "    active_child=$!",
        '    wait "$active_child"',
        lines[19],
        "    active_child=",
        *lines[20:24],
    ])
    return "\n".join(lines[:16]) + "\n" + BEFORE_BACKUP + backup + "\n" + AFTER_BACKUP


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        generated = build(args.source.read_bytes())
    except ValueError as error:
        parser.error(str(error))
    with args.destination.open("x") as output:
        output.write(generated)


if __name__ == "__main__":
    main()

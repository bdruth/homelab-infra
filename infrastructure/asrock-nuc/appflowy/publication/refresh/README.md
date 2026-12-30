# Saved edits for one existing AppFlowy publication

This is the Asrock companion to the read-only nginx publication bridge.
The owner approved automatically publishing edits to the existing pet-sitting
page. This covers its document body, including all subsequent saved edits.
Keep the public namespace, name, publication timestamp, metadata and view ID
pinned. Do not extend this to other pages without the owner's approval.

The host timer runs about 30 seconds after each check. It reads only the
configured page from PostgreSQL and, for an offloaded document, the corresponding
S3 object. The database connection uses a read-only transaction. The service
uses the host's root Podman access to read the existing AppFlowy container's
storage configuration in memory. Do not copy storage credentials into these
files or expose them to nginx. A separate unprivileged process decodes the saved
document and builds both the raw block map and the nested web representation.
Only the tree reachable from the configured page root is traversed.

The service reads the saved body every poll. An offloaded document can change
without any change to the PostgreSQL revision or timestamp. It skips decoding
when the revision, body hash and output hash match, with a full decode every
five minutes. Before replacing document.json atomically, it rechecks changed
offloaded content, publication status, revision and the existing file.
The same nginx reader remains responsible for live publication checks on
every request. A rename, republish or metadata change can invalidate the pin.
An explicit unpublish still blocks access. The native publication record and
old database snapshot are untouched.

## Operation

Run on Asrock with administrative access.

```sh
systemctl list-timers appflowy-refresh.timer
journalctl -u appflowy-refresh.service -n 20
python3 -B /opt/appflowy-refresh/test_refresh.py
```

If an object is pending, the service retries on the next tick. If decoding
fails, the last successfully rendered page can remain visible while published.
Use Unpublish to withdraw a page. Do not rely on a failed edit to remove
sensitive material. Test the signed-out snapshot URL and images after recovery.
An open browser tab may require a reload. Very recent changes must reach the
server's persistent storage first. Automatic updates of titles, child pages,
databases, embeds and complex custom blocks have not been verified.

If a specific edit is missing, compare the signed-out snapshot's nested
children and raw text map with the persisted document and a private copy of
the editing client's state. Successful timer runs only confirm the server
side. In the Dec 23 incident the Mac had 99 reachable blocks and the server
had 94, even after a restart. See Beads s1a.7.12 for reconciliation checks.
Preserve both copies before repair. Never use a whole profile as a public
source or overwrite a newer server document with a client export.

## Recovery

Preserve the root-only backup described in Beads issue homelab-infra-s1a.7.12.
It includes the original site, checksums, a private config.json and rollback.sh.
Keep all of those out of source control. Restore the matching reader and gateway
first. Before enabling the timer verify that the owner still wants the page's
current body published. Run the following as root from this source directory
on the same Ubuntu host (Python 3.14 with system boto3, pip, venv and ACL tools).
Set BACKUP to the verified private directory.
The checked-in refresh.py is the input to the storage retry renderer in
the parent directory. Use the rendered version and matching service drop-in
to reproduce the deployed service. Keep the timer stopped during recovery.

```sh
set -eu
dst=/opt/appflowy-refresh
install -d -m 755 "$dst"
install -m 644 render.py test_refresh.py requirements.txt "$dst/"
python3 ../render-refresh-backoff.py < refresh.py > "$dst/refresh.py.new"
chmod 644 "$dst/refresh.py.new"
mv -f "$dst/refresh.py.new" "$dst/refresh.py"
install -m 600 "$BACKUP/config.json" "$dst/"
python3 -m venv --without-pip "$dst/venv"
pip --python "$dst/venv/bin/python" install --only-binary=:all: -r requirements.txt
install -m 644 appflowy-refresh.service appflowy-refresh.timer /etc/systemd/system/
install -Dm 644 ../storage-backoff.conf /etc/systemd/system/appflowy-refresh.service.d/60-storage-backoff.conf
systemctl daemon-reload
python3 -B "$dst/test_refresh.py"
systemctl start appflowy-refresh.service
systemctl enable --now appflowy-refresh.timer
```

The tests use temporary output and an in-memory edit. They do not mutate the
live document. To pause refreshes, stop the timer and service. The saved
rollback script also restores the original public snapshot, which may contain
outdated information. Review it before a rollback.

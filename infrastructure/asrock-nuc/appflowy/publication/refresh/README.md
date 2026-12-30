# AppFlowy Public workspace publications

Use **Settings → Sites → Published Pages → … → Copy Link** on the Mac.
The link icon under **Share → Publish** also copies the public URL. The URL
uses the self-hosted domain followed by the namespace and the exact publish
name. Changing the path can break previously shared links.

## What becomes public

The owner approved the saved bodies of explicitly published documents in
the configured Public workspace, including **future edits**. Anyone with
a working URL can read its contents. Use Unpublish to withdraw a page.
Visitors may retain copies. An open tab may need a reload.

The timer checks again 30 seconds after each run. Allow time for sync,
server persistence and the poll. The read-only discovery query joins
active publications to their exact workspace, namespace and document.
Some new pages have no folder projection. The query checks the layout in
published metadata, any available projection, and deletion records.
No links, sibling pages or children are automatically published. An app
action that creates separate publication records for children includes them.
The root-owned process uses the existing Cloud object storage settings.
An unprivileged decoder exports reachable blocks and selected formatting
fields only. Interactive databases and complex custom embeds are outside
this bridge. Titles come from native publication metadata.

Each file under `/opt/appflowy-publish/pages/` is named by validated view
UUID. The first line pins the publication and metadata times. The remainder
is the web JSON document. Each request resolves the slug using the signed-out
Cloud metadata endpoint and verifies the view, namespace, name and times
against the current publication before serving the original JSON bytes.
Withdrawing the publication blocks the next request even before cleanup.
No public listing service, database changes or new host ports are required.

The timer reads saved bytes each tick because an S3 overwrite can leave
database timestamps unchanged. It caches unchanged conversions for up to
five minutes and rechecks changed objects and publication state before
atomic replacement. A failed render or storage outage may leave the last
verified body visible while published. Unpublish to remove sensitive data.
HTTP 502, 503 or 504 from storage triggers a 90-second retry delay.

## Verify and recover

Run these checks from the repository's `publication/` directory. Use the
pinned decoder environment for its tests. Fixtures are synthetic.

```sh
node --test test_reader.cjs
python3 -IB refresh/test_refresh.py
uv run --no-project --with-requirements refresh/requirements.txt python -B refresh/test_render_multi.py
```

On Asrock, keep the original gateway, both /opt directories (including
private settings) and the systemd units in a root-only backup outside the
checkout. Keep the original single-page document for rollback. Restore
`/opt/appflowy-refresh/config.json` mode 0600 from private backup. Required
fields are workspace UUID (`workspace`), approved `namespace`, HTTPS S3
`endpoint` and `bucket`. The workspace UUID differs from the namespace.
Never put database credentials, document files or site settings in Git.

Pause the timer and wait for the running service to finish. As root from
`publication/`, stage the reader config and validate it before reloading.
Use the gateway's Podman resolver as `CONTAINER_DNS`. The original Quadlet
mounts the site read-only in the container and joins appflowy-cloud_default.

```sh
set -eu
umask 077
site=/opt/appflowy-publish
dst=/opt/appflowy-refresh
work=$(mktemp -d)
ns=$(python3 -c 'import json; print(json.load(open("/opt/appflowy-refresh/config.json"))["namespace"])')
python3 render-site.py "$ns" --reader-dns "$CONTAINER_DNS" > "$work/nginx.conf"
install -d -m755 "$site" "$site/pages" "$dst"
install -m644 refresh/*.py refresh/requirements.txt "$dst/"
if [ ! -x "$dst/venv/bin/python" ]; then
    python3 -m venv --without-pip "$dst/venv"
    pip --python "$dst/venv/bin/python" install --only-binary=:all: -r "$dst/requirements.txt"
fi
install -m644 appflowy-publish.container /etc/containers/systemd/
install -m644 refresh/appflowy-refresh.service refresh/appflowy-refresh.timer /etc/systemd/system/
install -Dm644 storage-backoff.conf /etc/systemd/system/appflowy-refresh.service.d/60-storage-backoff.conf
systemctl daemon-reload
systemd-analyze verify appflowy-refresh.service appflowy-refresh.timer
systemctl start appflowy-refresh.service
install -m644 serve.js "$work/nginx.conf" "$site/"
if systemctl is-active --quiet appflowy-publish.service; then
    podman exec appflowy-publish nginx -t -c /site/nginx.conf
    podman kill --signal HUP appflowy-publish
else
    systemctl start appflowy-publish.service
fi
systemctl enable --now appflowy-refresh.timer
```

The publishing container runs as UID 101. Use Podman to signal its master.
When migrating the original single-page gateway, render a private candidate
with `python3 render-site.py "$ns" < original.conf > candidate.conf`.
This command rejects an already migrated or fenced config. For fresh recovery
use the saved multi-page gateway or render `gateway.conf.in` by substituting
the approved namespace for `@NAMESPACE@` once inside the AppFlowy server.
Keep the existing API and PDF routes. Test the candidate and the maintenance
fence with the actual gateway image. Follow the [gateway procedure](../../README.md)
to update the single-file bind mount in place. Run `nginx -t` and reload.

Verify the timer, a completed scheduled run, a signed-out document and its
images, an unknown slug returning 404, and the API health endpoint.
The internal metadata and status routes must remain inaccessible.

```sh
systemctl list-timers appflowy-refresh.timer
journalctl -u appflowy-refresh.service -n 20
```

For rollback, stop the timer with the service idle, restore only the old
reader route in the gateway, validate and reload it, then restore the matched
reader, refresher and systemd backups. Check the old snapshot before exposing
it. Reload systemd, validate the reader, signal it and restart the timer.
The original bridge only supports its one pinned publication. Unpublish any
page that should no longer be available through AppFlowy itself.

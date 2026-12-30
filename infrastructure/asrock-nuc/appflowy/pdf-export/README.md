# AppFlowy Web PDF export on Asrock

The pinned Web 0.18.4 Share dialog posts to
`/api/export/view/{workspace}/{view}/pdf`. OSS c5bcfd33 lacks that handler.
The existing Asrock gateway forwards only this route to a small container on
the AppFlowy network. No web asset replacement or public port is required.
The browser downloads the response directly. Export reflects saved content.

The handler reads the selected document with the request's bearer token
through the existing Cloud page-view API. With linked pages selected it
walks child documents, page mentions and matching internal page links in
the same workspace, up to two levels and 16 documents. Every page must pass
its own read check. Failed checks abort the download. It never requests the
database, a privileged credential or a public snapshot.

Only local workspace image blocks are fetched, via the fixed Cloud service.
Image types are restricted to common raster formats. Missing or external
images get placeholders. Links remain clickable, but the renderer cannot
fetch them. Interactive databases are not expanded. The output uses Letter
paper, numbered footers and selectable text. Large jobs are bounded to 6,000
blocks, 48 images, 48 MiB total upstream data and 45 seconds per worker.
The service has a read-only root, no persistent volume and no access log.
The downloaded file may contain private information.

## Build and verify

On Asrock, work from this directory. The Python base image is pinned by
digest. Use the existing cached base or fetch that digest first. Use a fresh
local tag for revisions and update the Quadlet to match before replacing a
running service. To regenerate the Python lock, use
`uv pip compile --python-version 3.13 --python-platform x86_64-unknown-linux-gnu --only-binary :all: --generate-hashes --no-annotate --no-header requirements.in -o requirements.txt`.

```sh
set -eu
image=localhost/appflowy-legacy-pdf:1
sudo -n podman build --pull=never --layers -t "$image" -f Containerfile .
sudo -n podman run --rm --pull=never --network=none --read-only \
  --cap-drop=all --security-opt=no-new-privileges --memory=768m \
  "$image" python -B -m unittest -v
sudo -n install -m644 appflowy-pdf.container /etc/containers/systemd/
sudo -n systemctl daemon-reload
sudo -n systemctl restart appflowy-pdf.service
sudo -n systemctl is-active appflowy-pdf.service
```

## Add the gateway route once

Run as the owner of the existing nginx configuration. Keep the original in
a private backup. Review the diff locally before installing. The renderer
rejects duplicate routes. Reapply this step if rebuilding the gateway from
an older template. Preserve the existing single-file bind mount by writing
in place. Keep a copy of the private gateway outside the checkout.

```sh
set -eu
umask 077
f="$HOME/AppFlowy-Cloud/nginx/nginx.conf"
work=$(mktemp -d)
cp -p "$f" "$work/original"
python3 render_gateway.py < "$work/original" > "$work/candidate"
diff -u "$work/original" "$work/candidate" || test "$?" -eq 1
nginx=appflowy-cloud-nginx-1
sudo -n podman exec -i "$nginx" sh -ec \
  'trap "rm -f /tmp/pdf-check.conf" EXIT; cat > /tmp/pdf-check.conf; nginx -t -c /tmp/pdf-check.conf' \
  < "$work/candidate"
cmp "$work/original" "$f"
echo "Keep the rollback copy in $work"
```

After checking that only the PDF location was added, in the same shell run

```sh
if ! cat "$work/candidate" > "$f" ||
   ! sudo -n podman exec "$nginx" nginx -t ||
   ! sudo -n podman exec "$nginx" nginx -s reload; then
    cat "$work/original" > "$f"
    sudo -n podman exec "$nginx" nginx -s reload
    exit 1
fi
```

A signed-out POST to a valid UUID pair should return 401. A GET should
return 405. Verify a signed-in download via Share → Export as → Export to PDF,
then check an image, a link, pagination and the linked-pages setting.
No re-login is required. A 502 can indicate an upstream read failure, missing
container or unsupported document structure. Inspect status and error types
only. Never copy bearer tokens into shell history or diagnostics.

To roll back, remove just the added location (or restore the private original
if the gateway has no later changes), test and gracefully reload nginx.
Then stop appflowy-pdf.service, remove its Quadlet and reload systemd.
The AppFlowy services and saved documents require no changes.

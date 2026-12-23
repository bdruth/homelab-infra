# AppFlowy restore checks

The Asrock AppFlowy build uses an S3 object for an active collab when its database
row has no inline bytes. Attachment verification alone does not cover those
collabs. Run this check against the archived objects from the same backup set
as the database dump. A restore that supplements the archive from live S3 does
not verify the backup.

After verifying the backup checksums and restoring the database into the
isolated AppFlowy test stack, export the required collabs from that restored
database. Keep the export and the manifest in private scratch.

```sql
SELECT coalesce(json_agg(json_build_array(workspace_id, oid)), '[]')
FROM af_collab
WHERE deleted_at IS NULL AND coalesce(len, 0) = 0;
```

Save the single JSON result as `restored-collabs.json`. The archive manifest
is a JSON array with an entry for each saved object. Each entry contains its
S3 `key`, its local `file` basename relative to the manifest directory, and
the SHA-256 of its compressed bytes in `sha256`.

```sh
python3 check-offloaded-collabs.py restored-collabs.json archive/manifest.json
```

The check uses Python 3 and `zstd`. It reports aggregate counts and
fails if a required object is absent, its bytes differ from the recorded digest,
or the compressed object cannot be opened. A failure can identify a gap that
already existed in the source data. Keep it visible and verify recovered
documents through the isolated AppFlowy API before treating the restore as sound.

## Legacy mobile health and published snapshots

Asrock runs the legacy AppFlowy Cloud API. Keep this exact rewrite inside its
existing `location /api` in `nginx/nginx.conf` so mobile setup reaches the
backend's health endpoint.

```nginx
rewrite ^/api/health$ /health break;
```

The files under `publication/` recover the read-only bridge for an existing
publication. Keep the original `document.json` and matching publication
metadata in the private host backup. Verify the saved document's hash before
restoring it. Use the saved metadata to render both `.in` templates.

| Placeholder | Source |
| --- | --- |
| `CONTAINER_DNS` | The DNS address for the AppFlowy Podman network, as used by the gateway |
| `NAMESPACE` | The saved document's `namespace` |
| `PUBLISH_NAME` | The saved document's `publishName` |
| `VIEW_ID` | The saved document's `view.viewId` |
| `PUBLISHED_AT` | `data.publish_timestamp` from the publication-info response captured with the document |
| `LAST_EDITED` | `data.view.last_edited_time` from the matching publication metadata response |

Use letters, digits, hyphens and underscores in the namespace and publish name.
Use the view UUID as recorded. Preserve the captured ISO 8601 UTC timestamp
and the positive integer edit time. A mismatch indicates that the saved
snapshot needs to be reverified against the publication.

Stage the rendered `nginx.conf`, `serve.js` and the verified `document.json` at
`/opt/appflowy-publish`, with read access for container UID 101. The existing
root Quadlet is `/etc/containers/systemd/appflowy-publish.container` and joins
`appflowy-cloud_default` without a published host port. Place the rendered
gateway location in the server block that fronts this AppFlowy Cloud instance.

During a restore, validate both nginx configurations before reloading. The exact
snapshot route should return the saved bytes while the matching publication is
public. An unpublished or changed document should return 404, malformed
publication state should return 503, and the two status routes should remain
internal. Verify `/api/health` and that other API paths still reach AppFlowy
Cloud unchanged.

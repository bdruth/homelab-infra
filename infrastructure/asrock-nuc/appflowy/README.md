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

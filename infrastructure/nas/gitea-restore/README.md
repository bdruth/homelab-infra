# Verify an isolated Gitea restore

Check the restored Gitea database and bare Git repository tree from the same
backup generation. Run the check on private restore media with network access
disabled. Keep the input backup read-only and use disposable copies for the
migration and rollback.

From a read-only PostgreSQL session in the isolated fixture, run
`repository-inventory.sql` with `psql -XAtq -v ON_ERROR_STOP=1`. Save its JSON
output in the private fixture. Use the repository root configured for the
restored application.

```bash
python3 check-repositories.py before-inventory.json restored-repositories > before.json
python3 check-repositories.py upgraded-inventory.json upgraded-repositories \
  --previous before.json > upgraded.json
python3 check-repositories.py rollback-inventory.json rollback-repositories \
  --previous before.json > rollback.json
```

The check matches nonempty database records to bare Git repositories, recognizes
wikis for those records, and reports missing empty repositories. It rejects
unexpected bare repositories and repositories that depend on external object
storage. The receipts include aggregate counts and digests of the database
inventory, Git refs, and HEAD. The migration and rollback must match the
accepted baseline.

Run the existing Git object-connectivity and application read checks as well.
Check local attachments, LFS, avatars, repository avatars, packages, Actions
logs and Actions artifacts from the matched application archive. Run the asset
checker against the archived input, then against the stopped baseline, migrated
and rollback copies.

```bash
python3 check-asset-parity.py restored-data > archived-assets.json
python3 check-asset-parity.py migrated-data --previous archived-assets.json
```

The asset checker compares regular file paths and bytes without reporting asset
names. It uses the archived local storage settings under the container's
`/data` mount. The fixture must preserve those settings and omit external
storage overrides. Shared custom paths, external storage and ambiguous layouts
require separate verification. A parity result does not prove the original
backup captured every database-referenced asset.

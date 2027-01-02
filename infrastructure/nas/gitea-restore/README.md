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

For attachment and LFS coverage, run `asset-reference-inventory.sql` with
`psql -XAtq -v ON_ERROR_STOP=1` against the matching isolated database for each
phase. Keep its JSON private. Read the archived inventory from a disposable
restored database before starting Gitea, then check the read-only application
archive against that inventory.

```bash
python3 check-asset-parity.py restored-data --references archived-references.json > archived-assets.json
python3 check-asset-parity.py migrated-data --references migrated-references.json --previous archived-assets.json
```

The checker requires every referenced attachment and LFS object to exist at
its configured location with the recorded length. It checks LFS content
against the object ID and compares the distinct object inventories across
phases. References from multiple repositories to the same LFS object share
one stored file. The other stores still use filesystem parity.

## Transfer into an isolated rehearsal

Use the approved Backup Explorer restore to a private staging path and verify
its completed copy receipt before transferring either component. Select an
absolute Unix deadline that leaves time before the next backup, and verify
NAS load and target capacity before calling the helper.

```bash
bash transfer-archive.sh "$stage" app "$archive_version" "$deadline_epoch"
```

The helper caps the stream at 16 MiB/s and includes SSH admission, the copy,
and final publication in the deadline. The source and receiving hosts each
enforce the same deadline for their archive processes, including when the
SSH client disconnects. Verify both peer clocks and GNU `timeout` before the
window. The deadlines allow up to ten seconds for termination before sending
SIGKILL. A failed or timed-out transfer leaves a private partial directory.
Inspect it and the existing receipt before another attempt. The helper does
not clear partials or trigger a Backup Explorer copy.

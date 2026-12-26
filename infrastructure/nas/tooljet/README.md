# ToolJet recovery rehearsal

The Synology ToolJet Compose project runs the legacy app against PostgreSQL 16.
Compose declares a PostgREST service, but the running project has only `server`
and `postgres`. A healthy sign-in page can coexist with a broken workspace API.
Track real-account workspace checks and the live PostgREST decision in
`homelab-infra-5ak.2.1`.

## Private workspace API on ToolJet 3.2.2-ce

Keep the PostgREST service on the ToolJet Compose network under the
`postgrest` alias and remove its published port. Leave
`PGRST_DB_ANON_ROLE` unset. Set
`PGRST_DB_PRE_CONFIG=postgrest.pre_config` so PostgREST discovers the
workspace schemas maintained by ToolJet.

Use [bootstrap-postgrest.sql](bootstrap-postgrest.sql) as the database
administrator in `tooljet_db`. It creates a dedicated `NOINHERIT`
authenticator and prompts for its password. The login has no superuser,
role creation, or row-level security bypass privileges. The application
signs requests for the workspace role.

Render the private service configuration from the saved project file:

```sh
python3 render-postgrest-compose.py < docker-compose.yaml > compose.candidate.yaml
```

In the ToolJet project directory, create a root-only `.postgrest-runtime`
directory. Provide the new authenticator's database URI in `database-uri`
and the existing ToolJet signing secret in `jwt-secret`. Set both files
to mode 0400, owned by UID 1000. The PostgREST container reads the two
files through separate read-only mounts.

Review the rendered Compose diff and keep the original file for recovery.
After enrollment, replace the project file and start only `postgrest`
using `docker compose up -d --no-deps --no-build --pull never postgrest`.
Verify database connections for the dedicated login and that anonymous
requests receive HTTP 401. To roll back, remove only the PostgREST
container, restore the original Compose file, and revoke the enrollment
and bootstrap grants before dropping the new login.

To enroll a workspace, first create it in ToolJet and confirm its UUID
with a ToolJet administrator. Run [enroll-workspace.sql](enroll-workspace.sql)
as the PostgreSQL administrator against `tooljet_db`. Pass the confirmed
UUID and the dedicated PostgREST login as psql variables.

```sh
psql -X --dbname tooljet_db \
  --set "workspace_id=$TOOLJET_WORKSPACE_UUID" \
  --set "authenticator=$TOOLJET_POSTGREST_LOGIN" \
  --file infrastructure/nas/tooljet/enroll-workspace.sql
```

The script checks the provisioned workspace role and schema. It grants
membership for that workspace with `SET TRUE`, `INHERIT FALSE` and
`ADMIN FALSE`, then tells PostgREST to reload its schema cache. Running
it again is safe. Confirm an existing account can read a table in the
enrolled workspace. To undo a new enrollment, revoke the matching
`user_<workspace UUID>` role from the dedicated PostgREST login in
`tooljet_db` and send `NOTIFY pgrst, 'reload schema'`.

The isolated legacy app and PostgREST 12.2.11 accepted a signed-in array
insert and returned both synthetic rows. Anonymous requests were denied,
and the workspace role could not access an unrelated schema. Stopping
PostgREST returned HTTP 500 for the workspace row read. Restarting the
private dependency restored both rows. Verify a read through an existing
account on the live instance before closing the workspace API bead.

## Candidate startup

The isolated rehearsal used these Linux AMD64 image manifests:

- ToolJet CE `3.21.101-ce-lts`
  `docker.io/tooljet/tooljet-ce@sha256:a3d83291d9c5d41e24f6a92239b44142da8339c281fb44a84d2f7c961b1fc860`
- PostgREST `12.2.11`
  `docker.io/postgrest/postgrest@sha256:80cb7dbcf58efcc5d65ff0a62ef012a8cf3b9959b751d2a548132796468a9123`

Apply the following override to a disposable copy of the Compose project. Keep
the image working directory `/app` and its stock `entrypoint`. The entrypoint
resolves `./server/entrypoint.sh` from `/app`, starts Redis, and runs database
setup. The command changes directories only after setup, so Node resolves
ToolJet's compiled modules from `/app/server`.

```yaml
services:
  server:
    command: ["/bin/sh", "-ec", "cd /app/server && exec node dist/src/main"]
```

Starting `node /app/server/dist/src/main` from `/app` let setup finish but
ToolJet failed to load modules under `/app/dist/src/modules`. With the override,
the exact candidate reported `3.21.101-ce-lts` after first boot and restart on
the same database, with 534 migration records on both boots.

## Restore acceptance

Restore both `tooljet` and `tooljet_db` and their PostgreSQL role definitions
in isolation. Keep the role export private. The direct upgrade from `3.2.2-ce`
failed because a migration expected `group_permissions`. The archive rehearsal
ran `3.16.33-ce-lts` first, then ran the candidate's migrations with a temporary
copy of `1771788082006-CreateCustomPageType.js` in the migration container. The
copy adds `IF NOT EXISTS` to `ALTER TYPE "page_type_enum" ADD VALUE 'custom'`
because the bridge already supplies that enum value. The final app boot uses
the stock image. The archived database advanced from 161 to 319 to 533
migration records, and stock startup left that count at 533.

Compare app and workspace data, queries, sources, and their relationships
against the checkpoint. The bridge migration
`1714626631309-CreateSampleDataSourceToExistingWorkspace.js` adds one global
PostgreSQL source named `Sample data source` for each existing organization.
Compare source membership per organization and investigate any extra or
missing source. The candidate's data migration
`BackfillEmptyConfirmationMessageOnDataQueries` fills a missing
`confirmationMessage` with an empty string. Compare that specific transformation
for each affected query and investigate every other option or source change.

### ToolJet CE 3.21.106 archive replay

The Dec 24, 2026 8:45 p.m. CST PostgreSQL checkpoint passed physical backup
verification and started on PostgreSQL 16.16 in disconnected GTi scratch. The
same bridge path advanced the database from 161 to 319 to 533 migrations.
The stock ToolJet CE `3.21.106-ce-lts` image used the startup override above
and advanced it to 539. Use the verified Linux AMD64 image
`docker.io/tooljet/tooljet-ce@sha256:212e8c425955d820ebdd1a5c798e223e878c4533376b50564ef8ff7c0b8be46d`.

The archived database recorded six migrations during the final hop. In addition
to the five release additions, it recorded
`1793300000000-CleanupLegacyBranchModel`, whose compiled file is identical in
both images. The retired tables and columns were already absent and there were
no branchless rows to repair. The retained branch rows matched, and the new
commit-tracking columns held their expected defaults. All three apps, the
workspace table, and the reconciled query and source relationships matched.
The archived copy had zero Form components and zero app edit-history rows
before and after the final hop. For a fresher checkpoint, check those counts
again. The Form migration can clear edit history for versions containing forms.

Inspect backup idleness and volume activity before staging the image or
starting an on-NAS rehearsal. A completed backup generation can still be
pruning old versions. Preserve the original database and Compose configuration
for rollback before activating the candidate. Test an existing account through
the normal ingress with PostgREST on the private Compose network.

### Private PostgREST verification

Keep PostgREST on the private Compose network. An authenticated ToolJet fixture
listed tables, inserted two synthetic rows using one object per request, and
read both rows after restarting ToolJet. Anonymous requests were denied.
Stopping PostgREST produced a 500 for workspace row reads while table metadata
still returned 200. Restarting PostgREST restored both rows. Sending the legacy
array-of-rows body to the ToolJet proxy returned HTTP 409 (`PGRST204`) with no
rows inserted. Check whether existing workflows use this request shape before
upgrading. Validate a representative read with an existing account before
closing the live workspace bead.

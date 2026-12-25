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

Use a separate database login with `NOINHERIT` and without superuser,
role creation, or row-level security bypass privileges. Grant that login
only database connection, usage of the `postgrest` schema, execution of
`postgrest.pre_config()`, and membership in the workspace roles it must
assume. The application signs requests for the specific workspace role.
Legacy ToolJet grants new workspace roles to its own database admin, so
verify provisioning for the separate PostgREST login before rollout.
Keep the database URI and JWT secret in the private configuration.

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

Keep PostgREST on the private Compose network. An authenticated ToolJet fixture
listed tables, inserted two synthetic rows using one object per request, and
read both rows after restarting ToolJet. Anonymous requests were denied.
Stopping PostgREST produced a 500 for workspace row reads while table metadata
still returned 200. Restarting PostgREST restored both rows. Sending the legacy
array-of-rows body to the ToolJet proxy returned HTTP 409 (`PGRST204`) with no
rows inserted. Check whether existing workflows use this request shape before
upgrading. Validate a representative read with an existing account before
closing the live workspace bead.

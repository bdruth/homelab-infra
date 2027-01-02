# Gmail backup scheduling after container restarts

The qualified GYB entrypoint starts a backup as soon as its container starts.
When the Synology midnight backup restarts Container Manager, that can add a
backup before the ordinary 2 a.m. run.

Build a replacement entrypoint from the exact verified image source:

```bash
python3 build_scheduled_entrypoint.py entrypoint.sh scheduled-entrypoint.sh
```

The builder checks the source digest before preserving the original explicit
commands, regular backup arguments, logging and failure notification. A
different upstream entrypoint requires a fresh review.

For each Gmail backup container, mount the generated entrypoint and
`claim-regular-slot.sh` read-only at `/cutover/scheduled-entrypoint.sh` and
`/cutover/claim-regular-slot.sh`. Set the Compose entrypoint to
`["/bin/bash", "/cutover/scheduled-entrypoint.sh"]`. Give each container its
own writable, persistent, private directory mounted at `/cutover/schedule`.
Keep the existing credential and backup-store binds.

The scheduler waits for 2 a.m. America/Chicago and permits a start during the
next two minutes. It persists an atomic claim before releasing the GYB command.
Later starts with the same claim wait for the following day, even when a
backup fails or is interrupted. Keep those claims through a container
recreation and during a rollback to the qualified incumbent image. A missing
or interrupted run requires separate review before any retry. On a spring
clock change without a local 2 a.m., wait for the next valid slot.

Rehearse both exact image digests in an isolated container with a fake GYB
command and verify the native Compose render before a quiet cutover. Check the
first ordinary slot and a later slot after the usual midnight Docker restart.

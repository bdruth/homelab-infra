# Synology Docker backup supervisor

DSM Task Scheduler task 19 currently stops Docker while Hyper Backup task 14 uploads the Docker and recordings shares. The selective supervisor stops the MinIO nginx container first and then the four MinIO nodes. It starts the nodes as soon as Task 14 logs both snapshots and Btrfs confirms that both are fresh, read-only snapshots of the expected shares. It starts nginx after the nodes are running.

The 120-second snapshot deadline and the 180-second health target both start at the first stop attempt. The
supervisor requests recovery if proof is missing, the backup exits early, or the Compose loop restarts the original
cohort. It retries failed start requests and records the outcome in `/var/lib/homelab-docker-backup/last.json`.
Once the original cohort is healthy, a backup that is still running can finish independently of the MinIO
interruption. A definitive success requires a healthy cohort within the target, snapshot proof within the deadline,
and a new successful Task 14 version.

The receipt records the archive version and its native `backup_result`. A
successful worker exit, matching completion record, newer successful
version, and error code zero confirm publication even if DSM already reports
`version_deleting`. That value reports retention work in progress. See
[Synology's Hyper Backup rotation documentation][rotation].

The active 90-second MinIO Compose loop blocks selective execution. For the pilot, pause the identified MinIO loop and leave the supervisor enough time to observe 105 seconds without a competing Compose command. The supervisor checks the original container IDs and start times throughout the stop interval.

The selective invocation checks for Hyper Backup workers and nonterminal
native task states before and after the quiet period, before each stop
group, and before starting Task 14. Tasks 14, 18, and 20 each need a recognizable
idle result. Missing status for any of these tasks blocks admission. Any native task reporting retention rotation
blocks admission even if its backup worker has exited. The supervisor
also blocks on a running `img_backup` or `synoimgbkptool` process whose
task ID is absent or ambiguous. The dry run lists those PIDs as `unkeyed`.
A refusal during
the stop sequence starts the affected original containers again. The
dry-run plan lists the worker PIDs and nonterminal states under
`hyper_backup_admission`. It queries Docker and expands the stop and
recovery commands once native backup activity is idle.

## Rehearsal

Run the tests with `python3 -m unittest -v` from the bundle directory. Copy the bundle to a private DSM directory for the native dry run. Set `mode` to `selective` in a scratch copy of `config.json` to inspect the proposed Docker commands and the live gates.

```sh
/usr/bin/python3 run.py --dry-run --config selective-scratch.json
/usr/bin/python3 run.py --dry-run --rollback --config selective-scratch.json
```

Both commands only inspect DSM. The second verifies the bundled legacy script against its configured SHA-256 digest and prints the legacy command that would be selected.

## Observe storage before a maintenance window

Copy `storage_readiness.py`, `run.py`, and `handoff.py` into a private directory
on Synology. Run the probe as root with DSM's Python. This example uses a
25% volume busy limit.

```sh
sudo -n /usr/local/bin/python3.13 -B storage_readiness.py --max-busy-percent 25
```

The default three 12-second intervals measure Volume1 and its backing
devices using the [Linux block I/O counters][diskstats]. The limit applies
to each device. The JSON also reports DSM
Hyper Backup activity, retention rotation, and observed Rustic or Restic
workers at the sample boundaries. It requires recognizable native states for
Tasks 14, 18, and 20. An idle terminal state can include a failed backup.
Check archive freshness and application health using the maintenance runbook.

`quiet` returns exit code 0 when all observations pass the supplied limit.
Without a volume limit, `observed` returns 0 with the measured intervals.
`busy` returns 1 for competing backup activity or a breached volume limit.
`unavailable` returns 2 for an unreadable or changing storage device or baseline.

## Verify jobs after a Hyper Backup package update

Run the read-only inventory before the update and again after the package
returns to service, before the next scheduled backup. On the NAS, pass the
ID of any separately maintained wrapper task.

```sh
umask 077
sudo -n /usr/local/bin/python3.13 -I hyper_backup_inventory.py --extra-schedule 19 > before.json
```

Repeat with `after.json`. Verify the package version and compare the
definitions in the two receipts.

```sh
jq -S .definitions before.json > before-definitions.json
jq -S .definitions after.json > after-definitions.json
diff -u before-definitions.json after-definitions.json
```

The inventory fingerprints job settings, repository settings, and native
scheduler records. It checks that the scheduler reports the matching ID,
state, and frequency. The receipts omit credentials and commands. Review
differences before relying on the schedule, then verify an ordinary scheduled
backup and restore a representative file from its completed archive.

A DSM configuration export omits schedules created by Hyper Backup. Keep the
repository access and archive verification material available for Synology's
supported relinking procedure. Relinking a multiversion archive requires the
original destination, and a repository can be linked to one task at a time.
[DSM configuration backup][configuration-backup] · [Relinking backup tasks][relink]

## Rollback after a pilot

The bundled `legacy-task19.sh` is the original script extracted from the existing task 19 scheduler record. The supplied configuration starts in legacy mode. Before enabling selective mode, save and verify the installer copy of the original DSM scheduler command.

With the supervisor installed and idle, `/usr/bin/python3 /usr/local/libexec/homelab-docker-backup/run.py --apply
--rollback` atomically selects legacy mode for the next Task 19 invocation. The command only changes the supervisor
configuration. For a full rollback, restore the original Task 19 command in DSM Task Scheduler. The Task 14
repository and schedule are managed by the existing DSM configuration.

[rotation]: https://kb.synology.com/en-in/DSM/help/HyperBackup/data_backup_settings?version=7

[diskstats]: https://docs.kernel.org/admin-guide/iostats.html

[configuration-backup]: https://kb.synology.com/en-au/DSM/help/DSM/AdminCenter/system_configbackup

[relink]: https://kb.synology.com/en-af/DSM/tutorial/How_to_relink_to_existing_backup_tasks_of_Hyper_Backup

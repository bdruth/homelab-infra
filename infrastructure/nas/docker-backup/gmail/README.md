# Gmail backup slot verification

Use the observer on Synology to check the two existing backups for a single
America/Chicago date. It reads the current containers, Compose files,
scheduler record, and bounded log metadata. It does not start a backup.

```bash
sudo -n /usr/local/bin/python3.13 -I -B verify_slot.py --date 2027-01-01
```

For the first run after a held cutover or rollback, supply `--handoff` with
the exact sealed native directory. The observer compares the appropriate
Compose override, images, and first-slot container starts to that receipt.
The original installation uses the sealed proof directory by default.

A verified result needs one ordinary 2 a.m. start per container, a successful
finish, and return to daily sleep. An in-progress observation exits 75.
An extra start or a terminal check with insufficient evidence exits 1.
A historical run cannot be verified from a newer container generation.
A live receipt covers events through its observation time.

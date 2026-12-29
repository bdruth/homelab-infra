# Personal Cowork collector

The browser playbook installs this extension alongside the stock AgentsView
extension. Reapply just this component with
`ansible-playbook -i services/agentsview/collectors.hosts.yml services/agentsview/cowork/playbook.yml`.
For a fresh install or key rotation, run the [combined playbook](../web/README.md#apply-and-verify)
to authorize both guest identities on CT104.
Restart Chrome after changing extension files. The dedicated browser session
must be signed into the owner's personal Claude account. No API key or cookie
is copied out of Chrome.

Every 30 minutes and on startup the extension looks for exactly one chat
organization advertising Claude Pro, Max or Ultra. It pins that UUID on first
match and requires it thereafter. The CT104 relay uses this same pin to filter
Claude chat sync. A scope mismatch stops capture. Check the account and plan
before changing the pin. Never switch accounts by silently replacing the file.

The read-only integration uses undocumented session and event lists reported in
[Claude Takeout's session notes](https://github.com/bearspear/claude-takeout/blob/main/docs/superpowers/specs/2026-11-26-code-sessions-design.md).
Only visible user and assistant text is exported. Tool payloads, images,
environment events and local CLI sessions are excluded. An incomplete event
page aborts publication of that conversation. The list API can cap results at
100 entries including CLI sessions. The newest listed sessions still sync,
while `limited: true` indicates that earlier history may be missing. The
`listed` count includes local sessions, and `checked` counts cloud sessions.
The live watch resume token can appear on a complete page. Only a next
cursor, a more-pages flag or a full list triggers the warning. Source
deletions do not delete saved files. A changed conversation replaces its
current on-disk transcript.

The Chrome native host runs as browser and writes under
`/var/lib/agentsview-cowork`. The five-minute upload timer sends only
`sessions/`, `organization` (when known) and `status.json` to CT104. Keep
the SSH private key and change markers outside the mirrored tree. Allow only
the public key with a forced write-only rsync command at the destination.

## Health

Check `systemctl status agentsview-cowork-upload.timer`,
`journalctl -u agentsview-cowork-upload.service` and
`cat /var/lib/agentsview-cowork/status.json` on the VM. Status carries Unix
seconds, aggregate counts and one of `ok`, `running`, `auth_required`,
`scope_required`, `incomplete`, `rate_limited` or `error`. Check the VM
console for a login challenge after authentication errors. The next alarm
retries automatically. Missing or stale status can indicate an extension or
native-host failure even when the upload timer succeeds.

After an extension update verify the new behavior in the status file.
Chrome for Testing can keep running a cached worker across restarts.
Version 1.0.3 uses a new extension ID with the matching native host origin
in both tasks.yml and receiver.py. Reapply all three files together.

## Synthetic checks

From this directory run `node --test test_collector.mjs` and
`python3 -B -m unittest test_receiver test_upload`. Tests use synthetic events
and a local rsync destination.

Set `AGENTSVIEW_TEST_BINARY` to a local v0.52.0 executable to include a
two-pass compatibility test. It runs offline with a temporary home and archive.

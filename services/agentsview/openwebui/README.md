# Open WebUI personal transcript collection

Deploy from the repository root with
`ansible-playbook -i services/inventory.yml services/agentsview/openwebui/deploy.yml`.
The play is standalone. It leaves the Open WebUI container and the existing
GTi Claude and Codex uploader alone.

The play pins the owner's Open WebUI UUID. A five-minute systemd timer runs
as the existing unprivileged uploader user. It opens the local Open WebUI
0.14 SQLite database read-only and filters both chats and messages by owner.
It needs no application credential. This assumes GTi's SQLite layout and
existing filesystem read permissions. Do not relax permissions for a new
deployment. If a migration changes the schema, adapt and dry-run the reader
before resuming collection.

Each pass walks saved chats, including archived ones, from the selected
message to its ancestors. It keeps the visible text, title, timestamps and
available reply models. Output-only responses use text blocks. The adapter
omits empty turns, alternate branches, files and structured tool events.
It does not sanitize secrets or markup embedded in message text. Temporary
chats are excluded. Normal edits replace the file at its stable ID.
Deleting a chat upstream does not remove archived copies. Failed conversions
leave the previous transcript intact.

AgentsView v0.52 has no Open WebUI provider. Sessions use the Claude JSONL
parser and therefore appear under the Claude agent, project `open_webui`.
The collector does not invent usage statistics. It compares serialized
content rather than relying on chat-level update timestamps. Only changed
files are rewritten. GTi stages them under
`/var/lib/agentsview-openwebui/-open-webui`. The restricted uploader key sends
that project to the existing NAS `beelink-gti/claude/projects` target.
Normal rsync supports shortened or edited conversations without deleting
files. CT104's independent mirror pulls them on its next pass.

The service reports aggregate counts and exception types only. After three
consecutive failures it sends a Pushover alert via the GTi watchdog credential
and sends a recovery when the next upload succeeds. This checks collection
and upload, not CT104 indexing or a powered-off GTi.

## Operations

Run `python3 -B -m unittest discover -s services/agentsview/openwebui` locally.
On GTi, run `/usr/local/bin/agentsview-openwebui --owner <UUID>` as bruth
with the UUID in the play for a read-only dry run. Use
`journalctl -u agentsview-openwebui.service -n 20` for recent results.
To pause, use `sudo systemctl disable --now agentsview-openwebui.timer`.
Already staged, uploaded and indexed transcripts are retained.

For a fresh backfill, compare the exported count, the number of JSONL files
under `/sources/beelink-gti/claude/projects/-open-webui` on CT104, and the
indexed session count for that path. The watcher may miss files created
while registering a new directory. Once the mirror has finished, use an
ordinary `POST /api/v1/sync` on the authenticated CT104 server to reconcile
missing files. Avoid a full resync, which reparses all transcripts.

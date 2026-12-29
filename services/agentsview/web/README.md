# Personal web chat imports

[VM 115](../../../infrastructure/agentsview-browser/README.md) holds a dedicated
Chrome profile. The [console](https://proxmox.cusack-ruth.name/?console=kvm&novnc=1&vmid=115&node=imac-pro-pve&resize=scale)
is the only place to sign in. Use the personal ChatGPT workspace and the
personal Claude account. Closing the console leaves Chrome running. Access
to the Proxmox console or host gives access to these browser sessions.

## Data flow

- CT104 runs the stock AgentsView 0.52.0 browser import every 30 minutes
  after the preceding run ends. A first import can take hours. The service
  polls Claude and ChatGPT sequentially because AgentsView serializes them.
  The public proxy has no extra permissions. The Chrome native host on the
  VM uses a forced SSH command on CT104. A private Unix socket proxy lets
  the relay talk to the existing daemon without database or API credentials.
- The relay filters Claude's organization list to the personal UUID pinned
  by the [Cowork extension](../cowork/README.md). The first successful
  Cowork organization check and five-minute upload must happen before
  ordinary Claude imports can run. Verify scope if a plan changes.
- The stock ChatGPT extension uses the current signed-in workspace. It
  fetches the regular and archived lists. Separate ChatGPT Projects require
  selecting their IDs in the AgentsView chatgpt configuration. Images and
  temporary or unsaved conversations are outside the browser collection.
  Extensions that store chats elsewhere are outside this feed.
- Cowork uses a separate write-only SSH key. Only the VM can use either key.
  The timer copies the session subtree to the standard Linux Cowork root in
  the backed-up /data volume. Neither rsync step deletes files. The
  [Open WebUI collector](../openwebui/README.md) uses the existing NAS path.
  The other web imports live in CT104's primary archive. The NAS standby
  does not mirror that database.
- The timer checks older Cowork and Open WebUI transcript files against the
  read-only index. Each run requests up to 20 individual retries via the
  daemon for missed arrivals. Files have a 15-minute grace period.
  Trash is respected. Removing a provider chat does not purge the archive.
- AgentsView 0.52 advances semantic indexing by conversation end time. An
  older import can wait for the daily reconciliation even when Full text
  finds it immediately. Each timer pass checks all four sources for chats
  imported at least 15 minutes ago with no entry in the vector mirror. It
  skips trash, automated sessions and chats with no user turns. If any are
  missing and the daemon is idle, the controller requests an embeddings
  backstop. This scans the archive and reuses unchanged embeddings.
  Requests are limited to one per six hours. The daily scan still handles
  edits to older chats that already have mirror entries.
- These collectors read private web interfaces. A provider change or
  sign-in challenge can interrupt capture. The provider terms restrict
  automation. The timers use normal Chrome sessions without exporting cookies.

## Apply and verify

From a git-crypt unlocked checkout, use an operator key with root SSH access
to VM 115 and CT104 and sudo access as bruth on GTi. The services inventory
provides GTi and Pushover settings. The [collector inventory](../collectors.hosts.yml)
adds the two guests and pins their SSH host keys. Run from the repository root.

```sh
ansible-playbook -i services/inventory.yml -i services/agentsview/collectors.hosts.yml services/agentsview/collectors.yml
```

The browser play generates two independent keys on VM 115. The web play
derives both public keys there and installs only the restricted commands on
CT104. Private keys stay on the VM. On an existing installation, add `--check`
for a dry run. Add `--tags browser,web` to omit GTi, `--tags web` for CT104
alone (still reads the browser identities), or `--tags openwebui` for GTi alone.
The browser play can restart the desktop when files change.

After a rebuild, verify the new host keys from the Proxmox console before
updating [VM 115's pin](../browser/known_hosts) or [CT104's pin](known_hosts).
Update the inventory and corresponding pin if the VM lease changes. CT104's
address is also used by the [relay](../browser/relay) and [uploader](../cowork/upload.sh).
Reapply the browser and web plays together to replace old authorizations.
Sign in on the console after a fresh browser installation.

The setup API opens Chrome's socket without a daemon restart. The daemon
reopens it automatically on boot. When modifying relay.py, reconnect the
browser after deployment for the new process to take effect. For a version
change update both ends, repeat the isolated test, then run the setup
command as agentsview on CT104 to refresh its local launcher.

On CT104 use these checks. The state files contain counts or status only.

```sh
systemctl status agentsview-browser.socket agentsview-browser.service agentsview-web.timer
journalctl -u agentsview-web.service -n 30
cat /var/lib/agentsview-web/*.json /var/lib/avcowork/status.json
systemctl start --no-block agentsview-web.service
```

A successful systemd exit means the controller ran. Check each provider's
last_success. Failures on two consecutive passes alert via Pushover, with
two hours of grace for initial setup. The next success sends a recovery.
For a semantic gap, `semantic-gap.json` records the count, first detection
and last accepted request in Unix seconds. A gap that persists for an hour
counts as a failure. A chat needs a vector for a current document in the
active search index. Verify the result with Semantic search after the build.
A Cowork list cap alone is logged. Pushover delivery needs CT104 running.
The Chrome VM can take around a minute to boot and SSH session startup
can take another 25 seconds on the guest. A disconnected relay should
reconnect automatically. Check the VM address against the SSH source
restriction if DHCP changes.

## Validation

Run `python3 -B -m unittest discover -s services/agentsview/web`. Set
`TEST_AGENTSVIEW` to the absolute path of the pinned Linux executable
to run the isolated two-pass test as an unprivileged account. It binds
loopback port 19841 under a temporary home, with a fresh API token and
synthetic browser replies. It needs no real browser session.

To pause imports on CT104, stop agentsview-web.timer and its service.
To disconnect the browser also stop agentsview-browser.socket and
agentsview-browser.service and shut down VM 115. The GTi Open WebUI timer
runs independently. Stopping collection leaves existing imports in place.

# AgentsView pilot on Synology

This role adopts the existing `agentsview-pilot` Compose project on `synology1`.
It does not bootstrap or import an archive. The native transcript sources,
SQLite database, offloaded images, token, and application configuration remain
under `/volume1/docker/compose/agentsview-pilot/` on the NAS. LXC 104
on iMac Pro serves AgentsView. The NAS service is a cold standby.

## Access design

- Browser URL: `https://agentsview.cusack-ruth.name/` on the LAN or tailnet.
- Internal Pi-hole CNAME: `agentsview.cusack-ruth.name` → `beelink.cusack-ruth.name`.
  No public Cloudflare DNS record is managed for this service.
- TLS: existing nginx on beelink and its `*.cusack-ruth.name` certbot certificate.
- nginx permits LAN and tailnet clients; the existing Authelia rule applies
  (LAN bypass, two-factor elsewhere). AgentsView independently requires its
  bearer token for every `/api/` request.
- nginx sends browser traffic to Proxmox LXC 104 at `192.168.7.58:8080`.
  The [LXC runbook](../../infrastructure/agentsview/README.md) covers the live
  backend and the procedure for switching back to Synology.
- During manual recovery, the Synology backend listens on
  `192.168.7.211:18080`. A NAS
  `mangle PREROUTING` rule drops incoming traffic to that published port
  before Docker processes it unless the source is the beelink proxy at
  `192.168.7.198`. A `DOCKER-USER` rule also covers forwarded packets.
  The former NAS loopback publication was removed after HTTPS
  validation. The handoff's Mac LaunchAgent was absent on this workstation;
  no loaded tunnel needed removal.
- The site is rooted at `/`; nginx forwards Host and HTTPS scheme, disables
  buffering, and allows one-hour stream reads. AgentsView `public_url` trusts
  the browser origin; no extra proxy stack or public ingress is installed.

## Managed files and convergence

- `services/agentsview/files/compose.yaml` pins the NAS pilot to `0.46.1`
  and preserves its `1026:100` runtime user, 4 GiB memory limit, 6 GiB memory
  plus swap, `cpu_shares: 256`, restart policy, and existing relative mounts.
- On the NAS Celeron J4125, `0.47.0` exited with SIGILL during `--version`.
  The published `0.48.0` Linux AMD64 image passed startup, SQLite migration,
  full-text search, and semantic search with synthetic data on that CPU.
  Before changing the production pin, verify a restore of the real archive
  on an isolated writable copy and check the NAS proxy paths. See
  `homelab-infra-dvj` and `homelab-infra-p3f`.
- `files/agentsview-entrypoint.sh` holds an exclusive container-owner lock
  and preserves a leftover `daemon.1.json` as `daemon.1.json.previous` before
  starting the server as PID 1. This works around 0.46.1 treating an old
  container's PID 1 as a live, unreachable database owner after an abrupt exit.
  Only use it for this single-container archive; do not add `init: true` or
  run it through `docker exec`. It leaves all database files and SQLite locks
  alone. Do not delete `container-owner.lock` while the container is running.
- Compose checks the daemon's responding status, not just its process state.
  Initial archive sync has a 15-minute grace period. During manual
  recovery, wait for `healthy` before switching the route.
- The NAS `agentsview-docker-events.service` records startup, shutdown, exit,
  signal, OOM and health transitions for the pilot in root-only
  `/var/log/agentsview/events.jsonl`. It keeps the current and previous 1 MiB
  files and reconnects when Docker returns after maintenance. Reconnect can
  only replay events still held by Docker. The `agentsview-events` Ansible tag
  installs the collector independently of the app.
- The NAS `agentsview-standby-health.timer` is disabled during normal
  operation. It checks the standby every minute when manually started.
  It uses DSM administrator notifications for an unexpected container restart,
  five minutes of unavailable or unreadable state, 90 minutes without first
  reaching readiness, or 15 minutes of unhealthy state after readiness. It
  correlates a Task 14 start with the native Docker stop interval to identify
  planned backup downtime. While Docker is stopped it also requires the exact
  backup worker to remain active. The `agentsview-standby-health` Ansible tag
  installs the timer and its private state. Run the monitor with `--check`
  for a read-only native probe.
- `services/agentsview/tasks/main.yml` checks that the pilot and ownership
  exist before copying Compose and setting `public_url` and
  `sync_idle_after = "0"` in the existing `data/config.toml`. It never
  writes the token. Upload sources and semantic search are separate
  Ansible-managed blocks in the same file.
- `services/agentsview/files/agentsview-proxy-firewall.sh` installs the NAS
  port restriction and runs as a Synology boot hook. The systemd timer
  checks it every minute and restores missing rules after firewall changes.
  The boot path still needs a full NAS reboot check in a maintenance window.
- `services/authelia-proxy/files/nginx/conf.d/agentsview.cusack-ruth.name.conf`
  defines the browser route to LXC 104.
- `services/pihole/vars/main.yml` lists the internal CNAME. The normal
  `services/pihole/main.yml` playbook renders a Pi-hole FTL v6.8 template and
  compares parsed TOML values before replacing live configuration. The
  `pihole-config` tag applies just this configuration through the same tasks.
- The proxy role's Grafana site and Compose template were reconciled to the
  live stack before this route was added. `services/authelia-proxy-only.yml`
  runs the complete existing proxy role without unrelated host roles.

The role is wired into `services/infrastructure.yml`. CI converges it
through `services/agentsview/test-playbook.yml`, which runs
`agentsview-only.yml` against `inventory.yml` only. That covers the NAS and
the Linux uploaders, while the Macs stay manual. CI checks the primary HTTPS route
and applies NAS recovery files without starting the standby. The proxy
role remains manual.
DNS remains under the normal infrastructure deployment workflow.

## Validation and operations

After applying, check DNS from the intended client network and the wildcard
certificate on `https://agentsview.cusack-ruth.name/`. Verify the HTML and a
referenced static asset, `/api/ping` with and without the bearer token,
`/api/v1/sync/status`, sessions, transcript retrieval, full-text search, and
the `/api/v1/events` stream. The token stays on the NAS at
`secrets/token`; never put it into a URL, repository file, or logs. A healthy
pilot has `startup_pending=false`, `archive_stale=false`, and no import
failures. The search example is
`/api/v1/search/content?pattern=docker&mode=fts&limit=10`.

After a NAS reboot, check that the firewall timer is enabled and active and
that the scoped `mangle PREROUTING` and `DOCKER-USER` rules are present. Check
`http://192.168.7.211:18080/api/ping` from beelink for HTTP 401 without a
token and from another LAN client for a TCP timeout. Allow the Synology app
to finish its initial sync before checking HTTP readiness. Check the browser
URL separately to verify the active LXC route.

On 2026-10-31, while the browser route used the Synology backend, both
Pi-hole nodes and this Mac resolved the CNAME. IPv4 and
IPv6 HTTPS validated the wildcard certificate. The HTML and a JavaScript
asset returned 200, `/api/ping` returned 401 without and 200 with a token,
and authenticated sync, sessions, transcript messages, full-text search, and
SSE `events_ready` checks passed. Sync status reported
`startup_pending=false`, `archive_stale=false`, and `failed=0`. A direct Mac
connection to the NAS upstream timed out while beelink reached it; NAS SSH
and Gitea remained available.

The original pilot was 567 native JSONL files, roughly 7.8 GiB, from
flexion-mac. The transcript uploaders below replace it with full history.
No source deletion or PostgreSQL is managed here. Keep `./data` owned by
UID 1026/GID 100; the daemon needs that ownership. The old Mac SSH tunnel is
no longer part of the managed access path.

Since 0.47, AgentsView pauses ingestion after `sync_idle_after` (default
10 minutes) without a client request. Uploads arrive while nobody is
browsing, so the role sets it to `"0"`. 0.46.1 ignores the key, so it is
in place for a future upgrade.

## Semantic and hybrid search

Search by meaning (`mode=semantic`) and keyword plus meaning
(`mode=hybrid`) use embeddings from Ollama on beelink-gti
(`nomic-embed-text`, 768 dimensions). Transcripts never leave the LAN.

- The role checks Ollama's `/api/tags` from the NAS and pulls the model
  through `/api/pull` when it is missing. The nvidia-gpu role is not
  involved.
- A managed `[vector]` block in `data/config.toml` names the server. With an
  explicit server AgentsView applies no model defaults, so the nomic
  `search_query:` and `search_document:` prefixes, the 2048-token context,
  and the 4000-character input limit are set in the block. Ollama runs with
  `OLLAMA_NUM_PARALLEL=1`, so the server uses `concurrency = 1`.
- Do not use Settings > Embeddings > Turn on in the web UI. It rewrites
  `config.toml` through a TOML encoder, which removes the Ansible markers and
  would make the next run add duplicate tables.
- The first index build starts by itself after the restart's startup sync
  (`run_after_sync`). To start or attach to a build by hand (0.46.1
  spelling; 0.47 moves it under `index`):

      docker exec agentsview-pilot-agentsview-1 agentsview embeddings build --yes

  After that, new messages are embedded after each sync, with a 24-hour
  backstop pass.
- Changing the model or dimension requires
  `agentsview embeddings build --full-rebuild --yes`.
- Check progress from beelink with `/api/v1/embeddings/status`, and search
  with `/api/v1/search/content?pattern=...&mode=semantic` or `mode=hybrid`.
  These modes also need the header `X-AgentsView-Search-Intent: semantic`,
  and they answer with an error until the first build finishes.
- The first build on 2026-11-12 covered 981,880 messages. Against the main
  Ollama at `concurrency = 1` it ran at about 33 to 36 per second, because
  the GPU sat idle between requests. The NAS stayed near idle.
- For a large build, use both RTX 3070s (the second is the Thunderbolt
  eGPU, attached after boot). On beelink-gti, start one transient Ollama per
  GPU and a balancer; none of it survives the nightly shutdown:

      for g in 0 1; do sudo systemd-run --unit=ollama-embed$g --uid=ollama --gid=ollama \
        --property=SupplementaryGroups="video render" --setenv=HOME=/usr/share/ollama \
        --setenv=CUDA_DEVICE_ORDER=PCI_BUS_ID --setenv=CUDA_VISIBLE_DEVICES=$g \
        --setenv=OLLAMA_VULKAN=0 --setenv=GGML_VK_VISIBLE_DEVICES=-1 \
        --setenv=OLLAMA_HOST=0.0.0.0:$((11435+g)) --setenv=OLLAMA_NUM_PARALLEL=4 \
        --setenv=OLLAMA_CONTEXT_LENGTH=2048 --setenv=OLLAMA_KEEP_ALIVE=24h \
        /usr/local/bin/ollama serve; done
      # nginx:1.27-alpine on the host network, port 11440, least_conn
      # upstream to 127.0.0.1:11435 and 127.0.0.1:11436, 300s timeouts.

  Vulkan must be off: `CUDA_VISIBLE_DEVICES` does not hide GPUs from
  Ollama's Vulkan backend, and an instance otherwise lands on the wrong
  card. Then run this role with
  `-e agentsview_embeddings_endpoint=http://192.168.7.151:11440/v1
  -e agentsview_embeddings_concurrency=12`. A synthetic benchmark from the
  NAS gave 170 to 184 documents per second through the balancer. Run the
  role again without the overrides when the build is done.

## Personal chat collectors

[VM 115](../../infrastructure/agentsview-browser/README.md) keeps Chrome
signed in. CT104 imports [ChatGPT and Claude](web/README.md) every 30
minutes. This includes saved phone and extension chats that appear in
the signed-in accounts' history. [Cloud Cowork](cowork/README.md) has
its own extension and upload timer. [Open WebUI](openwebui/README.md)
runs separately on GTi every five minutes and appears under the Claude
project `open_webui`. The component guides cover scope, alerts and recovery.

To redeploy from the repository root, unlock git-crypt and use a workstation
with root SSH access to VM 115 and CT104 and sudo access on GTi. Preview the
changes first, then repeat without `--check` to apply them.

    ansible-playbook -i services/inventory.yml \
      -i services/agentsview/collectors.hosts.yml \
      services/agentsview/collectors.yml --check

The playbook provisions the browser before authorizing its public keys on
CT104. After a rebuild, verify the guest SSH host keys through Proxmox,
refresh the checked-in host pins and addresses, then deploy and sign in
through the [VM console](web/README.md). Browser profiles, private SSH keys
and transcripts stay on their hosts. CI validates the collectors without
production credentials. Only the operator has SSH access to the browser VM.

## Transcript uploaders

Every host in the `agentsview_uploaders` group pushes its native Claude
(`~/.claude/projects`) and Codex (`~/.codex/sessions`) JSONL files to the NAS
every 15 minutes. The Linux hosts (beelink, beelink-gti, ubuntu-22) are in
`inventory.yml`. The Macs (brice-mbp-m1max, flexion-mac) are in
`agentsview/workstations.yml`, which is kept separate so that `hosts: all`
plays never target them. asrock-nuc and weewx-pi4 had no session history on
2026-10-31 and are not uploaders.

Apply everything with:

    ansible-playbook -i inventory.yml -i agentsview/workstations.yml agentsview-only.yml

The playbook creates each uploader's key, then configures the NAS, then
installs the uploader. How it works:

- Each uploader has its own key, `~/.ssh/agentsview_upload`, and pins the
  NAS host key in `~/.ssh/agentsview_known_hosts`. The pinned key is read
  from the NAS itself, not trusted on first use.
- On the NAS, each key's `authorized_keys` entry is `restrict` and forced
  through `bin/agentsview-upload-guard <dir>`. The guard allows only a
  receiving rsync with a fixed set of options into `sources/<dir>/claude/projects`
  or `sources/<dir>/codex/sessions`. It rejects reads, `--delete`, and
  every other option.
- `~/.local/bin/agentsview-upload` runs rsync with no `--delete`, so
  sessions that Claude or Codex later remove locally stay in the archive.
  Whole trees are sent, so fork and subagent parents arrive with their
  children. It makes three passes:
  - Claude, with `--append-verify`: `*.jsonl` transcripts and the
    write-once files beside them: `tool-results/**` (large tool outputs
    that the transcript holds only as a preview and a path) and
    `subagents/**/*.meta.json`.
  - Claude project `memory/*.md`, without `--append`, because those files
    are rewritten in place.
  - Claude `file-history/` (the checkpoints behind `/rewind`), with
    `--append-verify`.
  - Codex, with `--append-verify`: `*.jsonl` only.

  AgentsView indexes only the transcripts. The other files are kept on the
  NAS so the raw archive is complete.
- The schedule is LaunchAgent `name.cusack-ruth.agentsview-upload` on
  macOS (log: `~/Library/Logs/agentsview-upload.log`) and
  `agentsview-upload.timer` under systemd on Linux (log:
  `journalctl -u agentsview-upload`).
- `data/config.toml` holds a managed `session_sources` block with one
  folder and machine key per host from `agentsview_upload_sources` in
  `vars/main.yml`. flexion-mac keeps the pilot folder `sources/mac` and
  machine key `316226fb…`. A session keeps the machine key from its first
  import, so never change an existing key.
- The uploaders reach the NAS at its LAN address. A Mac away from home
  logs connection failures and catches up when it is back on the LAN.

To add a host, add it to `agentsview_uploaders` and to
`agentsview_upload_sources`, then rerun the playbook.

On 2026-10-31, the pilot `mac` `session_sources` entries were moved into
the managed block and `cursor_secret` was rotated. The earlier file is
`data/config.toml.pre-uploaders-20261031` on the NAS.

## Resuming an archived session

`~/.local/bin/agentsview-rehydrate` on every uploader restores a session
from the raw archive so Claude or Codex can resume it:

    agentsview-rehydrate <session id, codex:<id>, or an AgentsView URL>
    agentsview-rehydrate <id> --print       # restore, print the resume command
    agentsview-rehydrate <id> --cwd ~/src/x # original directory missing here
    agentsview-rehydrate <id> --at 234      # branch at AgentsView message 234
    agentsview-rehydrate "<a message's Resume command>"  # same, pasted
    agentsview-rehydrate "https://agentsview.cusack-ruth.name/...?msg=234"
    agentsview-rehydrate <id> --t3          # restore, then open it in T3 Code

- It restores from the raw files, not from AgentsView's database, so the
  transcript is byte for byte what the original wrote. For Claude it also
  restores the session's `tool-results`, subagent transcripts and
  `file-history`.
- It never overwrites local files. An identical or longer local transcript
  is kept; one that differs from the archive stops the restore.
- A session from another machine is forked by default
  (`claude --resume <id> --fork-session`, `codex fork <id>`), after a
  warning and, at a terminal, a prompt. Resuming it in place would write
  the same session id from two machines. The restored original is listed
  in `~/.local/state/agentsview/upload-exclude/` so the uploader does not
  send it again under this host.
- When the archive holds several copies of a session, it uses this
  machine's. A Claude session resumed from a second directory is saved
  under both project folders on the same machine; `--cwd` then picks the
  copy whose project folder matches that directory.
- It reads the archive with its own key, `~/.ssh/agentsview_read`, forced
  through `bin/agentsview-read-guard` on the NAS. That guard allows only a
  session lookup and rsync reads under `sources/`, so the read key cannot
  write and the upload key cannot read.
- `--at ORDINAL` (Claude only) branches at an AgentsView message instead
  of the session's end. The ordinal comes from AgentsView: a message's
  **Resume session** action copies a command naming `<id>-ordinal-<n>`, and a
  link to a message ends in `?msg=<n>`. Pasting either works without `--at`. AgentsView's own message-point command pastes a
  text rendering into a new session. This cuts the raw transcript at that
  message instead and saves the prefix under a new session id, with copies
  of the subagents, tool results and `/rewind` checkpoints. The branch
  holds exactly what Claude had at that moment. That matters most across
  compactions: Claude's own resume and fork always start from the latest
  compacted state, while a branch from before a compaction has the full,
  uncompacted context. At a user message the cut falls just before it and
  the prompt is sent again; at an assistant message the cut falls at the
  end of that turn. The branch is a new session on this machine, so it
  uploads like any other.
- `--t3` imports the restored session into the running T3 Code app
  instead of starting `claude` or `codex`. It works with `--at`.
  - It runs the same import as T3's welcome screen, for the T3 project
    that contains the session's directory. It gets a five-minute token
    from `t3 auth session issue`, exchanges it at
    `/api/auth/websocket-ticket/rpc`, calls `agentSessions.scan` and
    `agentSessions.import` over T3's `/ws` RPC, and then revokes the token.
    These are internal T3 interfaces, so a T3 update can break this.
  - T3 only imports transcripts changed in the last 30 days, so the
    restored transcript's modification time is set to now.
  - The import covers the whole project. Other recent sessions from that
    folder, such as `codex exec` runs, come in with it.
  - T3 resumes an imported session under its own id. A Claude session
    from another machine, or one given `--fork`, is copied under a new
    id, as `--at` does, and the original is not placed. When `--cwd` or
    home-directory mapping selects a different local project directory,
    the Claude copy uses that directory in its working-directory metadata
    so T3 can find the project. A Codex session from another machine needs
    `--in-place`.
  - T3 skips a Claude session without a real model reply, so a branch
    before the first reply stops with an error and leaves nothing behind.
  - T3 keeps every message of an imported Codex session and gives up past
    32 MiB of them (Claude sessions are cut to the last 200 messages).
    Before importing, the script estimates that cost and stops when a
    Codex session is clearly over it, and then imports a trimmed copy
    instead (see `--trim`). When T3 still skips a session, the script
    prints the reason from T3's server log.
  - `--trim` makes a short copy of a long Codex session. It writes
    a new Codex session, named after the original with " (trimmed)", that
    holds the session header, the last compaction and every complete record
    that follows. The copied history keeps its original bytes, including any
    session IDs appearing inside messages or tool output.
    Codex resumes from the last compaction anyway, so the model gets the
    same context; only the older history shown in T3 is left out. The
    original is not changed. `--trim` also works without `--t3`.
  - The folder must already be a T3 project. It finds the new thread by
    reading T3's state database read-only.
  - It works only on machines with T3 Code installed and running.
- What a resume cannot bring back: the machine state the session ran
  against (working tree, git state, MCP servers, permissions), Codex
  `generated_images/`, and tool-result paths that point into another
  machine's home directory.


## Starting the NAS standby for recovery

Run these commands on Synology:

    cd /volume1/docker/compose/agentsview-pilot
    sudo /usr/local/bin/docker compose -p agentsview-pilot --profile standby up -d
    sudo systemctl start agentsview-standby-health.timer

Wait for the standby to become healthy and check data freshness before
following the [LXC rollback runbook](../../infrastructure/agentsview/README.md).
After the primary is serving again, stop the timer and the NAS container:

    sudo systemctl stop agentsview-standby-health.timer
    sudo /usr/local/bin/docker compose -p agentsview-pilot --profile standby stop

# NVIDIA GPU Configuration Module

This Ansible module configures a system for AI/ML/CUDA workloads with NVIDIA GPU support.

## Features

- Installs NVIDIA drivers (version 580 by default, configurable)
- Configures CUDA toolkit and samples
- Sets up container runtime for GPU workloads
- Blacklists nouveau drivers for compatibility
- Configures thunderbolt eGPU support for external GPUs
- Installs essential development tools
- Installs latest docker-compose from GitHub
- Installs latest btop system monitor from GitHub
- Installs Ollama for running AI models locally
- Installs uv Python package manager and pipx
- Installs n8n AI workflow platform with NVIDIA GPU acceleration
- Installs Whisper ASR Webservice with NVIDIA GPU acceleration
- Installs Open WebUI with NVIDIA GPU acceleration
- Installs the Copilot API sidecar (OpenAI-compatible proxy for GitHub Copilot)
- Installs Watchtower for automatic container updates using beatkind/watchtower fork

## Requirements

- Ubuntu Noble (24.04)
- NVIDIA GPU compatible with driver version 580 (or other configured version)

## Module Structure

The module is organized into separate task files for better maintainability:

- `main.yml` - Main playbook that imports all task files
- `tasks/gpu_setup.yml` - Consolidated GPU-related tasks (driver, CUDA, repositories, eGPU)
- `tasks/packages.yml` - Installs base system packages
- `tasks/btop.yml` - Installs btop system monitor
- `tasks/ollama.yml` - Installs and configures Ollama
- `tasks/uv_manager.yml` - Installs uv Python package manager
- `tasks/n8n.yml` - Installs and configures n8n AI workflow platform
- `tasks/whisper_asr.yml` - Installs and configures Whisper ASR Webservice
- `tasks/open_webui.yml` - Installs and configures Open WebUI
- `tasks/nightly_shutdown.yml` - Installs the nightly power-off cron entry when `nightly_shutdown_enabled` is true and removes it when false
- `tasks/copilot_api.yml` - Installs and configures the Copilot API sidecar
- `tasks/open_terminal.yml` - Installs the Open Terminal sandbox that Open WebUI agents drive
- `tasks/searxng.yml` - Installs the SearXNG search backend for Open WebUI
- `tasks/chatgpt_proxy.yml` - Installs the per-seat ChatGPT subscription proxy and router for Open WebUI
- `tasks/watchtower.yml` - Installs and configures Watchtower for automatic container updates

## Usage

1. Copy `vars/main.example.yml` to `vars/main.yml` and customize as needed
2. Create host_vars file for your specific GPU server
3. Run the playbook:

```bash
ansible-playbook -i your_inventory.yml main.yml
```

## Feature Toggles

Each major component can be enabled or disabled using variables:

- `nvidia_install_gpu_drivers` - Whether to install NVIDIA GPU drivers
- `nvidia_install_cuda_toolkit` - Whether to install CUDA toolkit
- `nvidia_cuda_toolkit_packages` - NVIDIA CUDA toolkit packages to install. Defaults to `cuda-toolkit`. GTi pins the CUDA 13.0 runtime used by Colibri and installs versioned 13.2 and 13.5 toolkits. The CUDA alternative selects the default compiler.
- `install_btop` - Whether to install btop
- `install_ollama` - Whether to install Ollama
- `install_uv` - Whether to install uv Python package manager
- `install_n8n` - Whether to install n8n AI workflow platform
- `install_whisper_asr` - Whether to install Whisper ASR Webservice
- `install_open_webui` - Whether to install Open WebUI
- `install_copilot_api` - Whether to install the Copilot API sidecar (off by default)
- `install_open_terminal` - Whether to install Open Terminal and connect Open WebUI to it (off by default)
- `install_searxng` - Whether to install SearXNG and use it for Open WebUI web search (off by default)
- `install_chatgpt_proxy` - Whether to install the per-seat ChatGPT subscription proxy (off by default)
- `install_watchtower` - Whether to install Watchtower for automatic container updates
- `install_docker_compose` - Whether to install latest docker-compose
- `nvidia_configure_egpu` - Whether to configure thunderbolt eGPU support

## Testing

To test the playbook on a local system:

```bash
ansible-playbook -i test-inventory.yml test-playbook.yml
```

## Variables

See `vars/main.example.yml` for all available configuration options.

## Validation

After running the playbook, verify installation with:

```bash
nvidia-smi  # Should display GPU information
/usr/local/cuda/bin/nvcc --version  # Should display the selected CUDA compiler version
docker-compose --version  # Should display docker-compose version
ollama --version  # Should display Ollama version
btop --version  # Should display btop version
uv --version  # Should display uv version
docker ps | grep n8n  # Should show running n8n containers
docker ps | grep whisper  # Should show running Whisper ASR container
docker ps | grep open-webui  # Should show running Open WebUI container
docker ps | grep watchtower  # Should show running Watchtower container
```

### n8n AI Workflow Platform

After installation, access the n8n web interface at `http://localhost:5678/` (or the host/port configured in the variables). The platform includes:

- n8n workflow automation with AI capabilities
- Integration with system-installed Ollama for local LLM execution
- Qdrant vector database for embedding storage
- PostgreSQL for data storage
- Shared folder at `/opt/n8n-ai-starter-kit/data/shared` (configurable)

This implementation uses the system-wide Ollama service installed by the `ollama.yml` task, avoiding port conflicts and duplicating services.

#### Colibri email triage pilot

The workflow generators and synthetic fixtures live in [email-triage](email-triage/). Enable
`install_colibri_email_triage` after staging the pinned Colibri binary, Qwen3.8 model, prompt counter and mode-0600
`n8n-api.env` under `colibri_email_triage_dir`. Set `start_colibri_email_triage: false` to deploy the files before
starting the runtime. The service uses GPU 1. The inference endpoint on port 18081 and CPU prompt counter on port
18082 listen on the n8n container's loopback. Both use the same n8n Header Auth credential.

To build the CPU-only counter on the host, set `pilot_dir` to the staged Colibri directory and run:

```sh
install -d -m 0700 "$pilot_dir/prompt-tools"
cc -O2 -ffunction-sections -fdata-sections -I "$pilot_dir/colibri-v2.2.0/c" \
  -Wl,--gc-sections email-triage/colibri-count-prompt.c \
  -o "$pilot_dir/prompt-tools/count" -lm -pthread
```

- Install parser and bundler dependencies with `(cd email-triage && bun install --frozen-lockfile)`. Run `node
  --test email-triage/*.test.mjs` for classifier and Gmail parser tests. Run `bash email-triage/test-shadow.sh` for
  the isolated Podman integration. It uses cached n8n 2.49.5 and PostgreSQL 16 images and synthetic endpoints. Set
  `TRIAGE_TEST_ROOTFUL=1` to use the rootful Podman cache. On a test host without the build dependencies, set
  `TRIAGE_TEST_WORKER_JSON` to a worker generated with the fixture credential IDs `gmail ledger colibri`.
- Generate the synthetic manual workflow with `node email-triage/build-workflow.mjs <colibri-credential-id>`.
- For shadow mode, install `email-triage/ledger.sql` in a dedicated PostgreSQL database. Set up an OAuth credential with only `https://www.googleapis.com/auth/gmail.readonly`. Generate the live and backfill intakes with `build-intake.mjs`, the worker with `build-shadow-worker.mjs`, and the manual queue with `build-review-view.mjs`. The generators accept credential IDs and print importable JSON.
- Initialize the live Gmail history cursor before starting the unread inbox capture. Backfill records the IDs Gmail
  returns in paginated unread inbox results with a fixed rollout cutoff. Results reflect unread membership when
  Gmail serves each page. The ledger tracks messages removed or moved out of the inbox between listing and metadata
  retrieval. After capture, the worker processes backlog messages newest first and gives arriving mail priority at
  the next claim.
- The shadow queue shows proposals, cases needing review, alert candidates, and cursor health. It stores IDs and decision metadata. Mail content is processed in memory and workflow execution-data saving is disabled.
- The worker prefers inline plaintext and parses inline HTML in memory when the plain alternative is empty or
  unavailable. It skips embedded messages, attachments, link destinations, common hidden elements, and known quote
  containers. A new paragraph separated from explicitly marked plaintext quotes stays in the review. Ambiguous
  quote ownership goes to separate review. The inline MIME byte cap is 256 KiB. MIME and HTML structure limits have
  separate processing reasons.
- The private review service counts the full chat prompt and reserves 160 answer tokens. It reviews a fitting
  prompt as one request. Larger prompts are covered in up to ten overlapping, sequential windows. Each inference
  can take up to 20 minutes, with a 52-minute budget per message. n8n checks continuous coverage and evidence
  against the extracted text. A failed or incomplete review cannot clear a message as routine.
- The manual report separates uncertain classifications from aggregate processing-failure counts. Generate the separate, on-demand inspection workflow with `build-review-view.mjs <postgres-credential-id> --processing-failures`. Only the proposed queue candidates appear in Needs Attention.
- The optional `--first-pass` worker requires an Ollama model and a private HTTP origin configured through
  `colibri_email_triage_ollama_model` and `colibri_email_triage_ollama_url`. It can keep a small, fully reviewed
  message quiet after a validated routine result. Larger prompts, model failures, uncertain and actionable
  decisions, and high-risk payment, deadline, or security cues go through Colibri. The default worker sends reviews
  straight to Colibri.
- The `--serial-first-pass` generator provides a manual backfill worker for hosts that cannot keep both models
  resident. Use it with the current ledger and standalone prompt server. Set `TRIAGE_FIRST_PASS_WORKFLOW` to the
  imported workflow's ID and run `run-serial-backfill.sh` on the n8n host after capturing the backlog. The runner
  gives the Qwen batch exclusive review claims, yields between messages when live work arrives, and verifies that
  Qwen unloads and Colibri is ready before releasing the claim gate. Gmail intake stays active during the switch.
- Set `colibri_email_triage_context_tokens` to the measured context for this host. The launcher gives both the inference engine and the counter the same value.
- For actionable backlog candidates of any age, the worker reads same-thread metadata and the latest eligible later message. Explicit same-reference payment confirmations and safely expired options can clear a candidate. A recent actionable message can remain in the queue when it is the latest and the text supports the action. Unclear current status stays in the separate review view.
- If Gmail expires the history cursor, the live intake captures a fresh baseline and interleaves an inbox rescan with live polls. The scan starts one day before the last successful poll, bounded by workflow activation. It can recover newer mail missed during an outage. Other history HTTP errors retain the checkpoint so the same page can be retried.
- Temporary Gmail and Colibri errors return the message to the queue with a delay. A pending live retry keeps new backlog claims on hold until the live message is resolved. After three unsuccessful attempts, the message appears in the processing-failure view.
- After full coverage, Colibri can retry one invalid citation within the existing token and time budgets. The retry must return the same actionable category with an exact quote from that window. Unrecovered citations remain visible in Processing Failures.
- A notice that only says someone sent a message on another service, without the message text, is classified routine. The archive workflow then removes it from the Inbox.
- Every 15 minutes the cleanup workflow closes processing failures and separate-review messages (up to 100 per run)
  once they have left the Inbox or no longer exist, recording them as routine. It reads only Gmail labels and
  leaves a message in place when that read fails. Generate it with `node email-triage/build-failure-cleanup.mjs
  <gmail-read-credential-id> <postgres-credential-id> email_triage_rollout`.
- The [dashboard](https://n8n.cusack-ruth.name/webhook/gmail-triage) is a read-only page with mail review queues and a pipeline health section. It reads the `email_triage_rollout` schema and has its own n8n Basic Auth login. Generate it with `node email-triage/build-dashboard.mjs <postgres-credential-id> <login-credential-id>`.
- To count rollout workflow failures, apply `email-triage/rollout-errors.sql` to the rollout ledger and import the
  output of `node email-triage/build-rollout-errors.mjs <postgres-credential-id>`. Select the imported workflow as
  the Error Workflow on each active rollout workflow and publish the settings. The handler records workflow and
  execution identifiers and receipt times. It has no Gmail or notification credentials and saves neither successful
  nor failed handler execution data. A stored execution ID deduplicates repeated deliveries. Trigger failures
  without an execution ID are counted on receipt. The panel counts failures received in the last 24 hours, and a
  handler invocation removes records older than 30 days.
- When regenerating the seven approved active rollout workflows, set `EMAIL_TRIAGE_ERROR_WORKFLOW_ID` to the
  installed handler ID and `EMAIL_TRIAGE_SAVE_FAILED_EXECUTIONS=all`. Set these variables only for the rollout
  imports whose settings should be applied. Failed runs can retain message text and model prompts under n8n's
  instance retention settings. Successful production runs and manual runs are excluded from saving by these
  workflows.
- The mailbox owner can apply the Gmail labels **Triage: needed action** and **Triage: no action needed** to give
  explicit feedback. Apply `email-triage/feedback-snapshot.sql` as the rollout ledger owner and generate the
  read-only capture workflow with `node email-triage/build-feedback-capture.mjs <gmail-read-credential-id>
  <postgres-credential-id> <needed-label-id> <no-action-label-id>`. The workflow refreshes the current snapshot
  hourly and records only message and thread identifiers and the verdict. Messages carrying both labels are marked
  as conflicts. Draft anonymized classifier fixtures from unambiguous feedback and obtain owner review before
  adding those fixtures to the repository.

**Operating Gmail triage**

- To pause classification, stop `email-triage-serial-backfill.timer` on the host and unpublish the Gmail shadow worker in n8n. Let any in-flight review or serial batch finish when possible. The normal worker's 60-minute lease makes an interrupted claim eligible again. Keep live intake running to capture arrivals. Pause the backfill intake separately to stop collecting backlog pages.
- Pause Gmail label changes by unpublishing the Needs Attention label reconciliation workflow. Publishing it again reconciles pending label changes against Gmail. Remove the label in Gmail to dismiss a thread. A new actionable reply can reopen the thread.
- The [Pushover workflow](https://n8n.cusack-ruth.name/workflow/triage-rollout-alerts) checks for newly admitted Needs Attention threads every minute. It sends one normal-priority notification after Gmail confirms the label on a live message. A reopened thread starts a new admission. Backlog messages and admissions from before notification enablement stay quiet.
- To pause Pushover, unpublish the notification workflow. For a fresh start on re-enable, advance `email_triage_rollout.needs_attention_alert_settings.enabled_at` before publishing. Check `email_triage_rollout.alert` for confirmed, failed, or unknown dispatches. An unknown dispatch may already have reached Pushover and is left for inspection to avoid duplicate pushes.
- The [archive workflow](https://n8n.cusack-ruth.name/workflow/triage-rollout-archive) processes up to 24 completed
  routine decisions per minute, including earlier backlog decisions, once the capture is complete. It removes only
  the Inbox label from the reviewed message and verifies that Gmail preserved the other labels. Gmail's **Move to
  Inbox** restores an archived message. The archive ledger prevents a completed message from being archived again.
- To pause archiving, unpublish the archive workflow. It resumes from `inbox_archive` without reclassifying mail. Check `email_triage_rollout.inbox_archive_health` for the totals and last completion. A temporary Gmail error leaves the message in the archive queue for retry with only its ID and status code recorded.
- When a confirmed dismissal predates a new actionable reply, reconciliation checks Gmail history from the reply's arrival. If Gmail cannot prove the event order or provide enough history, check `gmail_reopen_order_unverified`, `gmail_label_history_expired`, or `gmail_label_history_incomplete` in the label-sync failure view before recovering the item.
- Run the shadow review to inspect queue age, the last live checkpoint, and captured versus accounted backlog counts. Use the processing-failure view to inspect error counts and open affected threads in Gmail. Confirm the relevant inference service and OAuth credential are healthy before resuming.
- Check `last_backfill_review` for the last completed backlog classification. `first_pass_batch_active` shows whether Qwen owns the review slot, and `colibri_backfill_deferred` shows how many pending messages Qwen passed on to Colibri.
- If the label workflow reports failures, inspect the counts in the review or processing-failure view and check the dedicated Gmail writer credential. The reconciler retries after reading the current thread state, so an ambiguous write response does not create a duplicate queue entry.
- Resume intake and review from their existing PostgreSQL checkpoints. History recovery can refresh the Gmail cursor automatically. Re-running a page or retrying a claim uses the same message ID in the ledger.
- To recover an interrupted serial batch, run the same batch runner again. It restores Colibri, verifies a full
  synthetic review, and releases the saved batch after any abandoned first-pass claim expires. If the probe fails,
  the runner restarts Colibri and checks again. If reviews remain paused, check `first_pass_batch` in the ledger
  and inspect `journalctl -u email-triage-serial-backfill.service` for the handoff result.
- For unattended serial batches, stage the runner and its root-only `run.env` under `/var/lib/n8n-email-triage/rollout-serial` and install the matching `email-triage-serial-backfill` systemd service and timer. Enable the timer after the ledger migration and backlog rollout. Stop the timer to prevent new batches and let an active service finish its handoff to Colibri.

### Whisper ASR Webservice

After installation, access the Whisper ASR API at `http://localhost:9000/` (or the host/port configured in the variables). The service provides:

- OpenAI-compatible Whisper API for automatic speech recognition
- GPU acceleration for faster transcription when NVIDIA drivers are installed
- Support for multiple Whisper model sizes (tiny, base, small, medium, large, large-v3)
- Uses faster-whisper for improved performance
- Data directory at `/opt/whisper-asr/data` (configurable) for persistent storage

The service automatically detects if GPU support is available and uses the appropriate compute type (float16 for GPU, int8 for CPU).

### Open WebUI

After installation, access the Open WebUI interface at `http://localhost:3000/` (or the host/port configured in the variables). The service provides:

- Modern web interface for interacting with Ollama models
- GPU acceleration for faster inference when NVIDIA drivers are installed
- Integration with local Ollama installation
- User management and conversation history

#### Agentic features

Open WebUI runs with native function calling, so models can chain tool calls on their own. The role enables the extras below with env vars, because `ENABLE_PERSISTENT_CONFIG=false` resets anything set in the admin UI on restart:

- `open_webui_enable_subagents` - `ENABLE_SUBAGENTS`: lets a model hand focused work to a parallel agent with `delegate_task`. Each delegation costs a full extra model call.
- `open_webui_enable_tool_search` - `ENABLE_TOOL_SEARCH` (experimental): keeps large tool definitions out of the context until the model asks for them.
- `open_webui_enable_tool_permissions` - `ENABLE_TOOL_PERMISSIONS` (experimental): adds an "Ask for approval" mode, chosen per user. The default stays "Full access".

#### Start-up reliability and monitoring

The Open WebUI unit is configured to recover automatically after a host restart.

- **GPU device spec.** `ExecStartPre` runs `nvidia-ctk cdi generate` into `/run/cdi`. Do not order the unit after `nvidia-cdi-refresh.service`: that unit runs after `multi-user.target`, which waits for this one, so it would be an ordering cycle. The role also removes the stale static `/etc/cdi/nvidia.yaml`.
- **Start window.** `TimeoutStartSec` is 600 seconds so a slow first boot (image pull, Playwright/Chromium install) is not killed half-way. A kill during start leaves the container stuck in "stopping".
- **Self-healing cleanup.** The unit uses `docker rm -f`, `--replace` and an `ExecStopPost` cleanup, so a leftover container cannot cause a "name already in use" restart loop.
- **Secrets.** The OpenAI keys, the OAuth client secret, `WEBUI_SECRET_KEY` and the Open Terminal key go in `/etc/open-webui/open-webui.env` (mode 0600), not in the unit file or `systemctl status`.
- **Watchdog.** `open-webui-watchdog.timer` probes `http://127.0.0.1:<port>/ready` every two minutes. After
  `open_webui_watchdog_down_grace_sec` of failures it removes the container, restarts the unit and sends a Pushover
  alert (credentials from `open_webui_watchdog_pushover_*`, or `pushover_token` and `pushover_user_id`). It sends a
  second alert on recovery. It runs on the same host, so it cannot report a host that is off; use an external check
  for that. Read its decisions with `journalctl -t open-webui-watchdog`.

### Open Terminal

When `install_open_terminal: true`, this role runs [open-webui/open-terminal](https://github.com/open-webui/open-terminal) as a systemd-managed container and passes `TERMINAL_SERVER_CONNECTIONS` to Open WebUI. The model gets a shell and a persistent home directory (`/opt/open-terminal/data`) where it can run commands, write and run code, process documents, and start servers with previews.

- Generate the key with `openssl rand -hex 24` and store it as `open_terminal_api_key` in the git-crypt-protected `vars/main.yml`.
- Open WebUI proxies requests server-side, so the key never reaches a browser.
- **Who can use it.** A connection with no access grants is admin-only. List Open WebUI user ids in `open_webui_terminal_user_ids` to let other accounts use it (find ids in the `user` table, or the admin user list). Everyone listed shares one container, one home folder and passwordless `sudo`. Set the list in `vars/main.yml`, because settings changed in the Open WebUI UI reset on restart.
- In a chat, pick the terminal from the cloud icon in the message box. Use a model that is reliable at multi-step tool calls.
- The container has unrestricted network egress and root-equivalent control of its own filesystem only. It is not given the Docker socket. Turn on "Ask for approval" if you want to review commands.

### SearXNG

When `install_searxng: true`, this role runs [SearXNG](https://github.com/searxng/searxng) and points Open WebUI at it (`WEB_SEARCH_ENGINE=searxng`), overriding `open_webui_web_search_engine`. The templated `settings.yml` adds `json` to `search.formats`, which Open WebUI requires. Generate `searxng_secret_key` with `openssl rand -hex 32`.

### ChatGPT subscription proxy

When `install_chatgpt_proxy: true`, this role lets Open WebUI use ChatGPT/Codex seats instead of API billing. It
runs one [ChatMock](https://github.com/RayBytes/ChatMock) container per seat and a Caddy router in front. Open
WebUI sends the signed-in user's email in a per-connection header, and the router sends the request to the
container holding that user's own login. Every user sees the same models and behavior. A user with no seat gets a
clear 403 and is never routed to someone else's login.

- **Not an approved integration.** OpenAI has said third-party clients using Sign in with ChatGPT are not an approved use, so it can stop working or draw account action at any time. Keep other model providers available.
- **Unofficial image.** The published ChatMock image predates GPT-6 support, so the role builds an image on the host from the commit in `chatgpt_proxy_chatmock_ref`. Bumping the ref builds a new image.
- **Per-seat image rollout.** Set `image_tag` on a single seat to use an already-built `localhost/chatmock` image. The role verifies that the image exists and restarts only seats whose units change. The login helper uses each seat's selected image.
- **Seats** are listed in `chatgpt_proxy_seats` (a `name` slug and the Open WebUI login `emails` for each). Add a connection to `open_webui_connections` as shown in `vars/main.example.yml`.
- **One-time login per seat**, as that seat's ChatGPT user, after the first deploy: `sudo chatmock-login <seat>`.
  It prints a short code and a URL; open the URL in any browser, sign in as that user, and enter the code
  (device-code sign-in, so nothing is pasted back). A seat's service stays inactive until its login exists. Logins
  are stored in `/opt/chatgpt-proxy/seats/<seat>/auth.json`; treat them like passwords.
- **Network.** ChatMock has no authentication of its own, so the seat containers publish no ports. Only the router is reachable, and it requires the shared key (`chatgpt_proxy_router_key`).
- **Billing.** Usage counts against each seat's included allowance. Make sure the workspace is not set to buy extra credits automatically.

### Copilot API Sidecar

When `install_copilot_api: true`, this role deploys [ericc-ch/copilot-api](https://github.com/ericc-ch/copilot-api)
as a podman/docker systemd unit on the same host as Open WebUI. The proxy translates between an
OpenAI/Anthropic-style API and a GitHub Copilot subscription, and it binds to `127.0.0.1:4141` so only co-located
services on the host can reach it. When Open WebUI is also enabled, the role appends the Copilot endpoint to
`OPENAI_API_BASE_URLS` so both providers show up in the model picker.

**Image source:** the container image is built and published by the dedicated Gitea Actions workflow (`.gitea/workflows/copilot-api-image.yml`) into the homelab Gitea registry. Run that workflow once before the first Ansible deploy, otherwise the host will fail to pull the image.

**One-time auth bootstrap (headless host):**

1. On a workstation with a browser, run `npx copilot-api@latest auth --show-token` and complete the GitHub device-code flow.
2. Copy the displayed token into the git-crypt-protected `services/nvidia-gpu/vars/main.yml` as `copilot_api_github_token`.
3. Re-run the role: `./services-pkgx-deploy.sh --playbook=services/nvidia-gpu/main.yml`.

**Operational notes:**

- The README of the upstream project warns that excessive automated requests can trigger GitHub's abuse detection. The defaults (`copilot_api_rate_limit_seconds: 30`, `copilot_api_wait_on_limit: true`) match the upstream recommendation.
- The token persists at `/opt/copilot-api/data` on the host; back it up if you want to avoid re-running the auth flow.
- Token rotation is manual — repeat the bootstrap procedure.

### Watchtower

This playbook installs the [beatkind/watchtower](https://github.com/beatkind/watchtower) fork, which automatically updates running Docker containers when new image versions are available. Key features:

- Automatic container updates based on schedule or polling interval
- Optional cleanup of old images to save disk space
- Support for label-based monitoring (only update containers with specific labels)
- Rolling updates to minimize service disruption
- Pushover notifications for update events

The service is configured with docker-compose and set to run daily at 4 AM by default, or at a specified interval. Container-specific update flags allow you to control which services get automatically updated:

```yaml
# Container update flags
watchtower_update_n8n: true              # Update n8n container
watchtower_update_postgres: false         # Don't update PostgreSQL container
watchtower_update_qdrant: true           # Update Qdrant container
watchtower_update_whisper_asr: true      # Update Whisper ASR container
watchtower_update_open_webui: true       # Update Open WebUI container
```

These flags add the appropriate labels to containers to enable or disable automatic updates. This is especially useful for database containers like PostgreSQL where updates should be performed manually with proper data migration.

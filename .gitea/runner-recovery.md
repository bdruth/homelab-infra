# Gitea Actions runner recovery

## Check the runner and queue

Use an authenticated instance administrator login for runner status. Use the
repository login for run and job status.

```bash
login=gitea.cusack-ruth.name
repo=bruth/homelab-infra

tea api --login "$login" /admin/actions/runners |
  jq '.runners[] | select(.name == "beelink-gti") | {id, name, status}'
tea actions runs list --login "$login" --repo "$repo" --status queued
tea actions runs list --login "$login" --repo "$repo" --status in_progress
```

Use the run's API `id` to list its jobs. The number in the Gitea Actions page
URL is the `run_number`.

```bash
tea api --login "$login" "/repos/$repo/actions/runs?limit=10" |
  jq '.workflow_runs[] | {id, run_number, status, conclusion}'
```

Set `run_id` to the selected `id` before checking its jobs.

```bash
tea api --login "$login" "/repos/$repo/actions/runs/$run_id/jobs" |
  jq '.jobs[] | {id, runner_id, runner_name, status, conclusion, steps}'
```

An offline runner can still have a running Docker container. The Dec 26 DNS
deployment in API run `18404`, attempt `1`, finished all deployment steps.
Runner `62` then logged a deadline while sending the final log and task-state
updates. Gitea retained the in-progress job and later showed the runner offline.
The recovered runner reached Gitea over HTTPS. The evidence establishes the
reporting timeout. The underlying cause of the missing reports remains unknown.

## Recover an idle runner

Check the job steps, GTi reachability, and the runner's live processes. If the
runner is online and can reach Gitea, let the original run reach a terminal state.
Verify completed work from the deployed service or the job's expected artifacts.
When the work already succeeded, keep the original run record and verify result
reporting on the next ordinary run. Use the smoke test below if a result is
needed sooner. Before replaying any job, confirm which steps and side effects
already occurred.

On GTi, inspect the existing container and check for job containers:

```bash
sudo docker inspect --format '{{.State.Status}} {{.State.StartedAt}}' gitea-act-runner
sudo docker top gitea-act-runner -eo comm
sudo docker ps --format '{{.Names}} {{.Status}}'
sudo docker exec gitea-act-runner wget -q -T 5 -O /dev/null \
  https://gitea.cusack-ruth.name/api/v1/version
```

Once the runner is offline, its API route responds, and its active jobs are clear,
restart the existing runner container with `sudo docker restart gitea-act-runner`.
Confirm Gitea shows the runner online and the container has a new start time.

## Verify status reporting

Dispatch **Actions Runner Smoke Test** on `main`. It runs `node --version` in the
same pinned job container used by the DNS workflow.

```bash
tea api --login "$login" -X POST \
  "/repos/$repo/actions/workflows/runner-smoke.yml/dispatches" -f ref=main
```

Confirm the job is assigned to `beelink-gti` and the workflow reaches a terminal
success. A successful step alone leaves final result reporting unverified.

[Gitea Runner configuration](https://docs.gitea.com/runner/reference/config-example/)
· [Workflow dispatch API](https://docs.gitea.com/api/operations/actions-dispatch-workflow/)

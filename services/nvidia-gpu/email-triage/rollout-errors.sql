CREATE TABLE IF NOT EXISTS email_triage_rollout.workflow_failure (
    workflow_id text NOT NULL CHECK (workflow_id ~ '^triage-rollout-[a-z0-9-]+$'),
    execution_id text CHECK (execution_id ~ '^[0-9]+$'),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    UNIQUE (workflow_id, execution_id)
);

CREATE INDEX IF NOT EXISTS workflow_failure_recorded_at_idx
    ON email_triage_rollout.workflow_failure (recorded_at);

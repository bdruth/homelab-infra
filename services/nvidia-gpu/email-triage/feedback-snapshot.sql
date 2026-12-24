CREATE TABLE IF NOT EXISTS email_triage_rollout.owner_feedback_snapshot (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    observed_at timestamptz NOT NULL,
    verdicts jsonb NOT NULL CHECK (jsonb_typeof(verdicts) = 'array')
);

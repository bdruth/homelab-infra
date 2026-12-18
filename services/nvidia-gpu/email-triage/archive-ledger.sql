CREATE TABLE IF NOT EXISTS email_triage.inbox_archive (
    message_id text PRIMARY KEY REFERENCES email_triage.message,
    token uuid,
    claim_until timestamptz,
    retry_after timestamptz,
    result text CHECK (result IN ('archived', 'outside_inbox', 'unavailable')),
    status_code integer,
    completed_at timestamptz
);

CREATE OR REPLACE VIEW email_triage.inbox_archive_candidates AS
SELECT m.message_id, m.thread_id, m.is_live, m.reviewed_at
FROM email_triage.message m
WHERE m.state = 'finished' AND m.category = 'routine'
    AND coalesce(m.review_reason, '') NOT IN ('gmail_message_removed', 'outside_inbox')
    AND (m.is_live OR EXISTS (
        SELECT 1 FROM email_triage.backfill_snapshot s
        WHERE s.message_id = m.message_id AND s.capture_status = 'queued'
    ))
    -- Archiving during pagination could change the Inbox search being captured.
    AND EXISTS (
        SELECT 1 FROM email_triage.checkpoint
        WHERE stream = 'backfill' AND cursor_value::jsonb->>'phase' = 'done'
    );

CREATE OR REPLACE FUNCTION email_triage.claim_inbox_archive(batch_size integer)
RETURNS TABLE (message_id text, thread_id text, token uuid) LANGUAGE sql AS $$
    WITH candidates AS (
        SELECT m.message_id, m.thread_id
        FROM email_triage.inbox_archive_candidates m
        JOIN email_triage.message lock_row USING (message_id)
        LEFT JOIN email_triage.inbox_archive a USING (message_id)
        WHERE a.completed_at IS NULL
            AND (a.claim_until IS NULL OR a.claim_until <= clock_timestamp())
            AND (a.retry_after IS NULL OR a.retry_after <= clock_timestamp())
        ORDER BY m.is_live DESC, m.reviewed_at DESC, m.message_id
        LIMIT least(greatest(batch_size, 0), 50) FOR UPDATE OF lock_row SKIP LOCKED
    ), claimed AS (
        INSERT INTO email_triage.inbox_archive AS a (message_id, token, claim_until)
        SELECT c.message_id, gen_random_uuid(), clock_timestamp() + interval '3 minutes'
        FROM candidates c
        ON CONFLICT ON CONSTRAINT inbox_archive_pkey DO UPDATE SET
            token = EXCLUDED.token, claim_until = EXCLUDED.claim_until
        WHERE a.completed_at IS NULL
            AND (a.claim_until IS NULL OR a.claim_until <= clock_timestamp())
            AND (a.retry_after IS NULL OR a.retry_after <= clock_timestamp())
        RETURNING a.message_id, a.token
    )
    SELECT c.message_id, c.thread_id, a.token FROM candidates c JOIN claimed a USING (message_id);
$$;

CREATE OR REPLACE FUNCTION email_triage.finish_inbox_archive(
    target_message_id text, claim_token uuid, outcome text, http_status integer
) RETURNS boolean LANGUAGE sql AS $$
    WITH updated AS (
        UPDATE email_triage.inbox_archive SET
            token = NULL, claim_until = NULL,
            result = NULLIF(outcome, 'retry'),
            status_code = http_status,
            completed_at = CASE WHEN outcome <> 'retry' THEN clock_timestamp() END,
            retry_after = CASE WHEN outcome = 'retry' THEN clock_timestamp() + interval '10 minutes' END
        WHERE message_id = target_message_id AND token = claim_token
            AND claim_until > clock_timestamp()
            AND outcome IN ('archived', 'outside_inbox', 'unavailable', 'retry')
        RETURNING 1
    ) SELECT EXISTS (SELECT 1 FROM updated);
$$;

CREATE OR REPLACE VIEW email_triage.inbox_archive_health AS
SELECT count(*) AS eligible,
    count(*) FILTER (WHERE a.result = 'archived') AS archived,
    count(*) FILTER (WHERE a.result = 'outside_inbox') AS outside_inbox,
    count(*) FILTER (WHERE a.result = 'unavailable') AS unavailable,
    count(*) FILTER (WHERE a.completed_at IS NULL) AS remaining,
    count(*) FILTER (WHERE a.retry_after > now()) AS waiting_to_retry,
    min(c.reviewed_at) FILTER (WHERE a.completed_at IS NULL) AS oldest_waiting_review,
    max(a.completed_at) AS last_completed
FROM email_triage.inbox_archive_candidates c
LEFT JOIN email_triage.inbox_archive a USING (message_id);

ALTER TABLE email_triage.thread_queue
    ADD COLUMN IF NOT EXISTS label_review_id text,
    ADD COLUMN IF NOT EXISTS label_anchor_id text,
    ADD COLUMN IF NOT EXISTS label_history_id numeric(30,0),
    ADD COLUMN IF NOT EXISTS label_sync_token uuid,
    ADD COLUMN IF NOT EXISTS label_sync_until timestamptz,
    ADD COLUMN IF NOT EXISTS label_sync_after timestamptz,
    ADD COLUMN IF NOT EXISTS label_sync_error text;

CREATE OR REPLACE FUNCTION email_triage.claim_label_threads()
RETURNS SETOF email_triage.thread_queue LANGUAGE sql AS $$
    WITH candidates AS (
        SELECT thread_id FROM email_triage.thread_queue
        WHERE active AND (label_sync_until IS NULL OR label_sync_until <= clock_timestamp())
            AND (label_sync_after IS NULL OR label_sync_after <= clock_timestamp())
        ORDER BY label_sync_after NULLS FIRST, urgent DESC, admitted_at, thread_id
        LIMIT 15 FOR UPDATE SKIP LOCKED
    )
    UPDATE email_triage.thread_queue AS queue
        SET label_sync_token = gen_random_uuid(),
            label_sync_until = clock_timestamp() + interval '3 minutes'
    FROM candidates WHERE queue.thread_id = candidates.thread_id
    RETURNING queue.*;
$$;

CREATE OR REPLACE FUNCTION email_triage.finish_label_sync(
    id text, reviewed_id text, token uuid, action text, detail text, event_history_id text
) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    current_thread email_triage.thread_queue;
BEGIN
    IF action NOT IN ('confirm', 'dismiss', 'error') OR action IS NULL
        OR (action <> 'dismiss' AND (detail IS NULL OR detail !~ '^[A-Za-z0-9_-]{1,100}$'))
        OR (action <> 'error' AND (event_history_id IS NULL OR event_history_id !~ '^[0-9]{1,30}$'))
    THEN RAISE EXCEPTION 'Invalid label reconciliation result'; END IF;

    PERFORM pg_advisory_xact_lock(8842, 1);
    SELECT * INTO current_thread FROM email_triage.thread_queue
    WHERE thread_id = id AND label_sync_token = token AND label_sync_until > clock_timestamp()
    FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;

    UPDATE email_triage.thread_queue SET label_sync_token = NULL, label_sync_until = NULL
    WHERE thread_id = id;
    IF NOT current_thread.active OR current_thread.message_id <> reviewed_id THEN RETURN false; END IF;

    IF action = 'dismiss' THEN
        IF current_thread.label_anchor_id IS NULL OR current_thread.label_history_id IS NULL
            OR event_history_id::numeric <= current_thread.label_history_id
            OR EXISTS (SELECT 1 FROM email_triage.message WHERE message_id = reviewed_id
                       AND arrival_history_id > event_history_id::numeric)
        THEN RETURN false; END IF;
        RETURN email_triage.dismiss_thread(id, reviewed_id, event_history_id::numeric);
    END IF;

    UPDATE email_triage.thread_queue SET
        label_sync_after = clock_timestamp() + CASE WHEN action = 'error' THEN interval '2 minutes' ELSE interval '30 seconds' END,
        label_sync_error = CASE WHEN action = 'error' THEN detail END,
        label_review_id = CASE WHEN action = 'confirm' THEN reviewed_id ELSE label_review_id END,
        label_history_id = CASE WHEN action = 'confirm' THEN event_history_id::numeric ELSE label_history_id END,
        label_anchor_id = CASE WHEN action = 'confirm' THEN detail ELSE label_anchor_id END
    WHERE thread_id = id;
    RETURN true;
END;
$$;

CREATE OR REPLACE VIEW email_triage.label_sync_failures AS
SELECT thread_id, message_id, label_sync_error, label_sync_after
FROM email_triage.thread_queue WHERE active AND label_sync_error IS NOT NULL;

-- Dedicated PostgreSQL schema for the email triage workflow.
-- Store Gmail IDs and decision metadata only. Fetch content for a claimed message.
CREATE SCHEMA IF NOT EXISTS email_triage;

CREATE TABLE IF NOT EXISTS email_triage.checkpoint (
    stream text PRIMARY KEY CHECK (stream IN ('live', 'backfill')),
    cursor_value text,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS email_triage.message (
    message_id text PRIMARY KEY,
    thread_id text NOT NULL,
    received_at timestamptz NOT NULL,
    is_live boolean NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'claimed', 'finished')),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    claim_token uuid,
    claim_until timestamptz,
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    category text CHECK (category IN (
        'routine', 'personal_reply', 'deadline', 'payment_exception', 'possible_compromise', 'uncertain'
    )),
    review_reason text CHECK (length(review_reason) <= 80),
    reviewed_at timestamptz,
    CHECK ((state = 'claimed') = (claim_token IS NOT NULL AND claim_until IS NOT NULL)),
    CHECK ((state = 'finished') = (category IS NOT NULL AND reviewed_at IS NOT NULL))
);

ALTER TABLE email_triage.message ADD COLUMN IF NOT EXISTS arrival_history_id numeric(30,0);
ALTER TABLE email_triage.message ADD COLUMN IF NOT EXISTS colibri_required boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS email_triage.first_pass_batch (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    token uuid NOT NULL
);

CREATE TABLE IF NOT EXISTS email_triage.backfill_snapshot (
    message_id text PRIMARY KEY,
    capture_status text NOT NULL CHECK (capture_status IN (
        'queued', 'message_removed_before_metadata', 'outside_inbox_before_metadata'
    )),
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS email_triage_message_pending_order_idx
    ON email_triage.message (is_live DESC,
        (CASE WHEN is_live THEN received_at END),
        (CASE WHEN NOT is_live THEN received_at END) DESC, message_id)
    WHERE state <> 'finished';

CREATE TABLE IF NOT EXISTS email_triage.thread_queue (
    thread_id text PRIMARY KEY,
    message_id text NOT NULL REFERENCES email_triage.message,
    active boolean NOT NULL,
    urgent boolean NOT NULL,
    dismissed_at timestamptz,
    admitted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE email_triage.thread_queue ADD COLUMN IF NOT EXISTS dismissed_history_id numeric(30,0);

CREATE TABLE IF NOT EXISTS email_triage.alert (
    incident_key text PRIMARY KEY,
    message_id text NOT NULL REFERENCES email_triage.message,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sending', 'sent', 'unknown', 'failed')),
    dispatch_token uuid,
    dispatch_deadline timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((state = 'sending') = (dispatch_token IS NOT NULL AND dispatch_deadline IS NOT NULL))
);

CREATE OR REPLACE FUNCTION email_triage.enqueue_page(
    source_stream text, expected_cursor text, next_cursor text, messages jsonb
) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    stored_cursor text;
BEGIN
    INSERT INTO email_triage.checkpoint (stream) VALUES (source_stream)
    ON CONFLICT DO NOTHING;
    SELECT cursor_value INTO stored_cursor FROM email_triage.checkpoint
    WHERE stream = source_stream FOR UPDATE;
    IF stored_cursor IS DISTINCT FROM expected_cursor THEN
        RETURN false;
    END IF;

    INSERT INTO email_triage.message (message_id, thread_id, received_at, is_live, arrival_history_id)
    SELECT item.message_id, item.thread_id, item.received_at, source_stream = 'live' AND item.is_live,
           CASE WHEN source_stream = 'live' THEN item.arrival_history_id END
    FROM jsonb_to_recordset(messages) AS item(
        message_id text, thread_id text, received_at timestamptz, is_live boolean,
        snapshot_status text, arrival_history_id numeric(30,0)
    )
    WHERE item.snapshot_status IS NULL OR item.snapshot_status = 'queued'
    ON CONFLICT (message_id) DO UPDATE SET
        is_live = email_triage.message.is_live OR EXCLUDED.is_live,
        arrival_history_id = least(email_triage.message.arrival_history_id, EXCLUDED.arrival_history_id)
    WHERE (EXCLUDED.is_live AND NOT email_triage.message.is_live)
       OR (EXCLUDED.arrival_history_id IS NOT NULL AND
           (email_triage.message.arrival_history_id IS NULL OR EXCLUDED.arrival_history_id < email_triage.message.arrival_history_id));

    IF source_stream = 'backfill' THEN
        INSERT INTO email_triage.backfill_snapshot(message_id, capture_status)
        SELECT item.message_id, item.snapshot_status
        FROM jsonb_to_recordset(messages) AS item(message_id text, snapshot_status text)
        WHERE item.snapshot_status IS NOT NULL
        ON CONFLICT (message_id) DO NOTHING;
    END IF;

    UPDATE email_triage.checkpoint SET cursor_value = next_cursor, updated_at = clock_timestamp()
    WHERE stream = source_stream;
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.begin_first_pass_batch()
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE batch_token uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(8842, 2);
    IF EXISTS (SELECT 1 FROM email_triage.message WHERE (is_live AND state <> 'finished')
        OR (state = 'claimed' AND claim_until > clock_timestamp())) THEN RETURN NULL; END IF;
    INSERT INTO email_triage.first_pass_batch(token) VALUES (gen_random_uuid()) ON CONFLICT DO NOTHING
    RETURNING token INTO batch_token;
    RETURN batch_token;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.end_first_pass_batch(batch_token uuid)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(8842, 2);
    IF EXISTS (SELECT 1 FROM email_triage.message WHERE state = 'claimed' AND claim_until > clock_timestamp())
    THEN RETURN false; END IF;
    DELETE FROM email_triage.first_pass_batch WHERE token = batch_token;
    RETURN FOUND;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.claim_message(lease interval, first_pass boolean)
RETURNS SETOF email_triage.message LANGUAGE plpgsql AS $$
BEGIN
    IF lease <= interval '0 seconds' THEN RAISE EXCEPTION 'claim lease must be positive'; END IF;
    PERFORM pg_advisory_xact_lock(8842, 2);
    IF first_pass IS DISTINCT FROM EXISTS (SELECT 1 FROM email_triage.first_pass_batch) THEN RETURN; END IF;
    IF first_pass AND EXISTS (SELECT 1 FROM email_triage.message WHERE is_live AND state <> 'finished')
    THEN RETURN; END IF;
    IF EXISTS (SELECT 1 FROM email_triage.message
               WHERE state = 'claimed' AND claim_until > clock_timestamp())
    THEN RETURN; END IF;

    UPDATE email_triage.message SET state = 'finished', category = 'uncertain',
        review_reason = 'claim_attempts_exhausted', reviewed_at = clock_timestamp(),
        claim_token = NULL, claim_until = NULL
    WHERE state = 'claimed' AND claim_until <= clock_timestamp() AND attempt_count >= 3;

    RETURN QUERY
    WITH candidate AS (
        SELECT message_id FROM email_triage.message
        WHERE ((state = 'pending' AND available_at <= clock_timestamp())
            OR (state = 'claimed' AND claim_until <= clock_timestamp()))
          AND (NOT first_pass OR (NOT is_live AND NOT colibri_required))
          AND (is_live OR NOT EXISTS (
              SELECT 1 FROM email_triage.message AS live
              WHERE live.is_live AND live.state <> 'finished'
          ))
          AND (is_live OR NOT EXISTS (
              SELECT 1 FROM email_triage.checkpoint
              WHERE stream = 'backfill'
                AND (CASE WHEN cursor_value LIKE '{%' THEN cursor_value::jsonb ->> 'phase' END) = 'snapshot'
          ))
        ORDER BY is_live DESC, CASE WHEN is_live THEN received_at END,
            CASE WHEN NOT is_live THEN received_at END DESC, message_id
        LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    UPDATE email_triage.message AS item
    SET state = 'claimed', claim_token = gen_random_uuid(),
        colibri_required = item.colibri_required OR first_pass,
        claim_until = clock_timestamp() + lease, attempt_count = attempt_count + 1
    FROM candidate WHERE item.message_id = candidate.message_id
    RETURNING item.*;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.claim_message(lease interval)
RETURNS SETOF email_triage.message LANGUAGE sql AS $$
    SELECT * FROM email_triage.claim_message(lease, false);
$$;

CREATE OR REPLACE FUNCTION email_triage.finish_message(
    id text, token uuid, result_category text, result_reason text DEFAULT NULL
) RETURNS boolean LANGUAGE sql AS $$
    WITH finished AS (
        UPDATE email_triage.message SET state = 'finished', category = result_category,
            review_reason = result_reason, reviewed_at = clock_timestamp(),
            claim_token = NULL, claim_until = NULL
        WHERE message_id = id AND state = 'claimed' AND claim_token = token
          AND claim_until > clock_timestamp()
        RETURNING message_id
    )
    SELECT EXISTS (SELECT 1 FROM finished);
$$;

CREATE OR REPLACE FUNCTION email_triage.settle_first_pass(id text, token uuid, quiet boolean)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE candidate email_triage.message;
BEGIN
    PERFORM pg_advisory_xact_lock(8842, 2);
    IF NOT EXISTS (SELECT 1 FROM email_triage.first_pass_batch) THEN RETURN false; END IF;
    SELECT * INTO candidate FROM email_triage.message
    WHERE message_id = id AND claim_token = token AND state = 'claimed'
      AND claim_until > clock_timestamp() AND colibri_required
    FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    IF quiet AND NOT candidate.is_live THEN
        RETURN email_triage.finish_message(id, token, 'routine', 'first_pass_routine');
    END IF;
    UPDATE email_triage.message SET state = 'pending', claim_token = NULL, claim_until = NULL,
        available_at = clock_timestamp(), attempt_count = greatest(attempt_count - 1, 0)
    WHERE message_id = id;
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.admit_message(id text, target integer DEFAULT 10)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    candidate email_triage.message;
    existing email_triage.thread_queue;
    is_urgent boolean;
BEGIN
    -- Serialize admissions so workers cannot independently fill the last ordinary seat.
    PERFORM pg_advisory_xact_lock(8842, 1);
    SELECT * INTO candidate FROM email_triage.message
    WHERE message_id = id AND state = 'finished'
      AND category IN ('personal_reply', 'deadline', 'payment_exception', 'possible_compromise');
    IF NOT FOUND THEN RETURN false; END IF;
    is_urgent := candidate.category IN ('payment_exception', 'possible_compromise')
        OR (candidate.category = 'deadline' AND candidate.review_reason IS NOT DISTINCT FROM 'deadline_imminent');

    SELECT * INTO existing FROM email_triage.thread_queue WHERE thread_id = candidate.thread_id;
    IF existing.dismissed_at IS NOT NULL AND (CASE
        WHEN existing.dismissed_history_id IS NOT NULL AND candidate.arrival_history_id IS NOT NULL
        THEN candidate.arrival_history_id <= existing.dismissed_history_id
        ELSE candidate.received_at <= existing.dismissed_at END)
    THEN RETURN false; END IF;
    IF NOT coalesce(existing.active, false) AND NOT is_urgent
       AND (SELECT count(*) FROM email_triage.thread_queue WHERE active AND NOT urgent) >= target
    THEN RETURN false; END IF;
    IF existing.active AND existing.urgent = is_urgent
       AND (SELECT (received_at, message_id) >= (candidate.received_at, id)
            FROM email_triage.message WHERE message_id = existing.message_id)
    THEN RETURN true; END IF;

    INSERT INTO email_triage.thread_queue (thread_id, message_id, active, urgent)
    VALUES (candidate.thread_id, id, true, is_urgent)
    ON CONFLICT (thread_id) DO UPDATE
    SET message_id = CASE WHEN EXCLUDED.urgent OR NOT email_triage.thread_queue.active
                            OR NOT email_triage.thread_queue.urgent
                         THEN EXCLUDED.message_id ELSE email_triage.thread_queue.message_id END,
        active = true,
        urgent = EXCLUDED.urgent OR (email_triage.thread_queue.active AND email_triage.thread_queue.urgent),
        admitted_at = CASE WHEN email_triage.thread_queue.active
                           THEN email_triage.thread_queue.admitted_at ELSE clock_timestamp() END;
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.refill_queue(target integer DEFAULT 10)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    candidate_id text;
    added integer := 0;
BEGIN
    PERFORM pg_advisory_xact_lock(8842, 1);
    FOR candidate_id IN
        WITH candidate AS (
            SELECT DISTINCT ON (m.thread_id) m.message_id, m.thread_id, m.is_live, m.category, m.received_at
            FROM email_triage.message m
            LEFT JOIN email_triage.thread_queue q USING (thread_id)
            WHERE m.state = 'finished' AND m.category IN ('personal_reply', 'deadline')
                AND NOT coalesce(q.active, false)
                AND (q.dismissed_at IS NULL OR CASE
                    WHEN q.dismissed_history_id IS NOT NULL AND m.arrival_history_id IS NOT NULL
                    THEN m.arrival_history_id > q.dismissed_history_id
                    ELSE m.received_at > q.dismissed_at END)
            ORDER BY m.thread_id, m.is_live DESC, (m.category = 'deadline') DESC,
                m.received_at DESC, m.message_id
        )
        SELECT message_id FROM candidate
        ORDER BY is_live DESC, (category = 'deadline') DESC, received_at DESC, message_id
        LIMIT greatest(target - (SELECT count(*) FROM email_triage.thread_queue WHERE active AND NOT urgent), 0)
    LOOP
        IF email_triage.admit_message(candidate_id, target) THEN added := added + 1; END IF;
    END LOOP;
    RETURN added;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.dismiss_thread(id text, reviewed_message_id text, removal_history_id numeric)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(8842, 1);
    UPDATE email_triage.thread_queue SET active = false, dismissed_at = clock_timestamp(),
        dismissed_history_id = removal_history_id
    WHERE thread_id = id AND message_id = reviewed_message_id AND active;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM email_triage.refill_queue();
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION email_triage.dismiss_thread(id text, reviewed_message_id text)
RETURNS boolean LANGUAGE sql AS $$
    SELECT email_triage.dismiss_thread(id, reviewed_message_id, NULL::numeric);
$$;

CREATE OR REPLACE FUNCTION email_triage.enqueue_alert(id text, incident text)
RETURNS boolean LANGUAGE sql AS $$
    WITH queued AS (
        INSERT INTO email_triage.alert (incident_key, message_id)
        SELECT incident, message_id FROM email_triage.message
        WHERE message_id = id AND is_live AND state = 'finished'
            AND (category IN ('payment_exception', 'possible_compromise')
                OR (category = 'deadline' AND review_reason = 'deadline_imminent'))
        ON CONFLICT DO NOTHING
        RETURNING incident_key
    )
    SELECT EXISTS (SELECT 1 FROM queued);
$$;

CREATE OR REPLACE FUNCTION email_triage.claim_alert(dispatch_window interval)
RETURNS SETOF email_triage.alert LANGUAGE sql AS $$
    WITH candidate AS (
        SELECT incident_key FROM email_triage.alert WHERE state = 'pending'
        ORDER BY created_at, incident_key LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    UPDATE email_triage.alert AS item SET state = 'sending',
        dispatch_token = gen_random_uuid(), dispatch_deadline = clock_timestamp() + dispatch_window
    FROM candidate WHERE item.incident_key = candidate.incident_key
    RETURNING item.*;
$$;

CREATE OR REPLACE FUNCTION email_triage.finish_alert(incident text, token uuid, outcome text)
RETURNS boolean LANGUAGE sql AS $$
    WITH updated AS (
        UPDATE email_triage.alert SET state = outcome, dispatch_token = NULL, dispatch_deadline = NULL
        WHERE incident_key = incident AND state = 'sending' AND dispatch_token = token
            AND outcome IN ('sent', 'unknown', 'failed')
        RETURNING incident_key
    )
    SELECT EXISTS (SELECT 1 FROM updated);
$$;

CREATE OR REPLACE FUNCTION email_triage.expire_alert_claims()
RETURNS SETOF text LANGUAGE sql AS $$
    UPDATE email_triage.alert SET state = 'unknown', dispatch_token = NULL, dispatch_deadline = NULL
    WHERE state = 'sending' AND dispatch_deadline <= clock_timestamp()
    RETURNING incident_key;
$$;

CREATE OR REPLACE FUNCTION email_triage.complete_review(
    id text, token uuid, result_category text, result_reason text
) RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    IF result_category = 'uncertain' AND result_reason IN ('gmail_get_retryable', 'model_request_retryable') THEN
        UPDATE email_triage.message
        SET state = 'pending', claim_token = NULL, claim_until = NULL,
            available_at = clock_timestamp() + attempt_count * interval '1 minute'
        WHERE message_id = id AND state = 'claimed' AND claim_token = token
            AND claim_until > clock_timestamp() AND attempt_count < 3;
        IF FOUND THEN RETURN true; END IF;
        result_reason := CASE result_reason
            WHEN 'gmail_get_retryable' THEN 'gmail_get_retries_exhausted'
            ELSE 'model_request_retries_exhausted'
        END;
    END IF;
    IF NOT email_triage.finish_message(id, token, result_category, result_reason)
    THEN RETURN false; END IF;
    PERFORM email_triage.admit_message(id);
    RETURN true;
END;
$$;

CREATE OR REPLACE VIEW email_triage.needs_attention AS
SELECT q.thread_id, q.message_id, q.urgent, m.category, m.received_at, q.admitted_at
FROM email_triage.thread_queue AS q
JOIN email_triage.message AS m USING (message_id)
WHERE q.active;

CREATE OR REPLACE VIEW email_triage.manual_review AS
SELECT thread_id, message_id, received_at, reviewed_at, review_reason
FROM email_triage.message
WHERE state = 'finished' AND category = 'uncertain';

CREATE OR REPLACE VIEW email_triage.processing_failures AS
SELECT * FROM email_triage.manual_review
WHERE review_reason IN (
    'claim_attempts_exhausted', 'gmail_get_failed', 'gmail_get_retries_exhausted',
    'older_thread_metadata_unavailable', 'older_thread_message_unavailable', 'older_thread_text_unavailable',
    'gmail_labels_unavailable', 'gmail_format_invalid', 'missing_plain_text', 'quoted_or_empty',
    'extraction_limit', 'mime_bytes_limit', 'mime_structure_limit', 'html_structure_limit',
    'token_count_failed', 'prompt_too_long', 'invalid_window_report', 'invalid_window_coverage',
    'incomplete_window_coverage', 'model_request_failed', 'model_request_retries_exhausted',
    'incomplete_or_invalid_completion', 'invalid_json', 'invalid_schema',
    'invalid_evidence', 'unmatched_evidence'
);

CREATE OR REPLACE VIEW email_triage.shadow_alert_candidates AS
SELECT message_id, thread_id, category, received_at, reviewed_at
FROM email_triage.message
WHERE is_live AND state = 'finished' AND (category IN ('payment_exception', 'possible_compromise')
    OR (category = 'deadline' AND review_reason = 'deadline_imminent'));

CREATE OR REPLACE VIEW email_triage.health AS
SELECT
    count(*) FILTER (WHERE state <> 'finished' AND is_live) AS live_pending,
    count(*) FILTER (WHERE state <> 'finished' AND NOT is_live) AS backfill_pending,
    min(received_at) FILTER (WHERE state <> 'finished' AND is_live) AS oldest_live_pending,
    min(reviewed_at) FILTER (WHERE category = 'uncertain') AS oldest_manual_review,
    (SELECT updated_at FROM email_triage.checkpoint WHERE stream = 'live') AS last_live_checkpoint,
    (SELECT count(*) FROM email_triage.alert WHERE state IN ('unknown', 'failed')) AS alerts_to_inspect,
    (SELECT count(*) FROM email_triage.backfill_snapshot) AS backfill_captured,
    (SELECT count(*) FROM email_triage.backfill_snapshot s
     LEFT JOIN email_triage.message m USING (message_id)
     WHERE s.capture_status <> 'queued' OR m.state = 'finished') AS backfill_accounted,
    (SELECT cursor_value::jsonb ->> 'phase'
     FROM email_triage.checkpoint WHERE stream = 'backfill' AND cursor_value LIKE '{%') AS backfill_capture_phase,
    min(received_at) FILTER (WHERE state <> 'finished' AND NOT is_live) AS oldest_backfill_pending,
    max(reviewed_at) FILTER (WHERE is_live) AS last_live_review,
    min(claim_until) FILTER (WHERE state = 'claimed') AS active_claim_expires_at,
    max(reviewed_at) FILTER (WHERE NOT is_live) AS last_backfill_review,
    count(*) FILTER (WHERE state = 'pending' AND NOT is_live AND colibri_required) AS colibri_backfill_deferred,
    count(*) FILTER (WHERE review_reason = 'first_pass_routine') AS first_pass_routine_count,
    EXISTS (SELECT 1 FROM email_triage.first_pass_batch) AS first_pass_batch_active
FROM email_triage.message;

CREATE TABLE IF NOT EXISTS email_triage.needs_attention_alert_settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    enabled_at timestamptz NOT NULL
);

CREATE OR REPLACE FUNCTION email_triage.claim_needs_attention_alert()
RETURNS TABLE (incident_key text, thread_id text, dispatch_token uuid)
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM email_triage.expire_alert_claims();
    RETURN QUERY
    WITH candidate AS (
        SELECT q.thread_id, q.message_id, k.incident
        FROM email_triage.thread_queue q
        JOIN email_triage.message m USING (message_id)
        JOIN email_triage.needs_attention_alert_settings s ON q.admitted_at >= s.enabled_at
        CROSS JOIN LATERAL (
            SELECT 'needs-attention:' || q.thread_id || ':' || extract(epoch FROM q.admitted_at)::text AS incident
        ) k
        WHERE q.active AND q.label_review_id = q.message_id AND m.is_live
            AND NOT EXISTS (SELECT 1 FROM email_triage.alert a WHERE a.incident_key = k.incident)
        ORDER BY q.admitted_at, q.thread_id
        LIMIT 1
    ), claimed AS (
        INSERT INTO email_triage.alert AS a (incident_key, message_id, state, dispatch_token, dispatch_deadline)
        SELECT c.incident, c.message_id, 'sending', gen_random_uuid(), clock_timestamp() + interval '2 minutes'
        FROM candidate c
        ON CONFLICT ON CONSTRAINT alert_pkey DO NOTHING
        RETURNING a.incident_key, a.dispatch_token
    )
    SELECT a.incident_key, c.thread_id, a.dispatch_token
    FROM claimed a JOIN candidate c ON c.incident = a.incident_key;
END;
$$;

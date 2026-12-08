BEGIN;

DO $$
DECLARE
    claimed email_triage.message;
    previous_token uuid;
    dispatch email_triage.alert;
    index_number integer;
BEGIN
    IF NOT email_triage.enqueue_page('backfill', NULL, 'page-2', '[
        {"message_id":"old-1","thread_id":"thread-a","received_at":"2026-10-01T12:00:00Z"}
    ]') THEN RAISE EXCEPTION 'backfill page was not enqueued'; END IF;

    BEGIN
        PERFORM email_triage.enqueue_page('live', NULL, 'bad-cursor', '[
            {"message_id":"rolled-back","thread_id":"thread-b","received_at":"2026-11-24T12:00:00Z","is_live":true},
            {"message_id":null,"thread_id":"thread-b","received_at":"2026-11-24T12:01:00Z","is_live":true}
        ]');
        RAISE EXCEPTION 'invalid page advanced checkpoint';
    EXCEPTION WHEN not_null_violation THEN NULL;
    END;
    IF EXISTS (SELECT 1 FROM email_triage.message WHERE message_id = 'rolled-back')
        OR EXISTS (SELECT 1 FROM email_triage.checkpoint WHERE stream = 'live')
    THEN RAISE EXCEPTION 'failed page left partially committed state'; END IF;

    IF NOT email_triage.enqueue_page('live', NULL, 'history-2', '[
        {"message_id":"new-1","thread_id":"thread-b","received_at":"2026-11-24T12:00:00Z","is_live":true}
    ]') THEN RAISE EXCEPTION 'live page was not enqueued'; END IF;
    IF email_triage.enqueue_page('live', NULL, 'stale', '[]')
    THEN RAISE EXCEPTION 'stale checkpoint was accepted'; END IF;
    IF NOT email_triage.enqueue_page('live', 'history-2', 'history-3', '[
        {"message_id":"new-1","thread_id":"thread-b","received_at":"2026-11-24T12:00:00Z","is_live":true}
    ]') OR (SELECT count(*) FROM email_triage.message) <> 2
    THEN RAISE EXCEPTION 'replayed message was duplicated'; END IF;

    SELECT * INTO claimed FROM email_triage.claim_message(interval '3 minutes');
    IF claimed.message_id IS DISTINCT FROM 'new-1'
    THEN RAISE EXCEPTION 'backfill blocked a newer live item'; END IF;
    IF EXISTS (SELECT 1 FROM email_triage.claim_message(interval '3 minutes'))
    THEN RAISE EXCEPTION 'a second worker could claim with the inference slot leased'; END IF;
    previous_token := claimed.claim_token;
    UPDATE email_triage.message SET claim_until = clock_timestamp() - interval '1 second'
    WHERE message_id = 'new-1';
    SELECT * INTO claimed FROM email_triage.claim_message(interval '3 minutes');
    IF claimed.message_id IS DISTINCT FROM 'new-1' OR claimed.claim_token IS NOT DISTINCT FROM previous_token
    THEN RAISE EXCEPTION 'abandoned claim was not recovered'; END IF;
    IF email_triage.finish_message('new-1', previous_token, 'routine')
    THEN RAISE EXCEPTION 'stale worker overwrote current claim'; END IF;
    IF NOT email_triage.finish_message('new-1', claimed.claim_token, 'payment_exception')
    THEN RAISE EXCEPTION 'valid worker could not complete review'; END IF;

    SELECT * INTO claimed FROM email_triage.claim_message(interval '3 minutes');
    IF claimed.message_id IS DISTINCT FROM 'old-1'
    THEN RAISE EXCEPTION 'completed review was reclaimed'; END IF;
    PERFORM email_triage.finish_message('old-1', claimed.claim_token, 'payment_exception');
    IF email_triage.enqueue_alert('old-1', 'old-incident')
    THEN RAISE EXCEPTION 'backfill produced an alert'; END IF;

    IF NOT email_triage.enqueue_alert('new-1', 'live-incident')
    THEN RAISE EXCEPTION 'live alert was not queued'; END IF;
    IF email_triage.enqueue_alert('new-1', 'live-incident')
    THEN RAISE EXCEPTION 'alert idempotency failed'; END IF;
    SELECT * INTO dispatch FROM email_triage.claim_alert(interval '1 minute');
    IF dispatch.incident_key IS DISTINCT FROM 'live-incident'
    THEN RAISE EXCEPTION 'live incident not dispatched'; END IF;
    UPDATE email_triage.alert SET dispatch_deadline = clock_timestamp() - interval '1 second'
    WHERE incident_key = 'live-incident';
    PERFORM email_triage.expire_alert_claims();
    IF EXISTS (SELECT 1 FROM email_triage.claim_alert(interval '1 minute'))
        OR (SELECT state FROM email_triage.alert WHERE incident_key = 'live-incident') <> 'unknown'
    THEN RAISE EXCEPTION 'ambiguous delivery was silently retried'; END IF;

    INSERT INTO email_triage.message (
        message_id, thread_id, received_at, is_live, state, category, reviewed_at
    ) VALUES
        ('ordinary-1', 'ordinary-thread-1', clock_timestamp() - interval '1 minute', true,
         'finished', 'personal_reply', clock_timestamp()),
        ('ordinary-2', 'ordinary-thread-2', clock_timestamp() - interval '1 minute', true,
         'finished', 'deadline', clock_timestamp());
    IF NOT email_triage.admit_message('ordinary-1', 1)
    THEN RAISE EXCEPTION 'ordinary item did not take the open place'; END IF;
    IF email_triage.admit_message('ordinary-2', 1)
    THEN RAISE EXCEPTION 'ordinary queue exceeded its available places'; END IF;
    IF NOT email_triage.dismiss_thread('ordinary-thread-1', 'ordinary-1')
    THEN RAISE EXCEPTION 'ordinary dismissal failed'; END IF;
    IF (SELECT message_id FROM email_triage.thread_queue WHERE active) IS DISTINCT FROM 'ordinary-2'
    THEN RAISE EXCEPTION 'eligible overflow was not promoted after dismissal'; END IF;

    FOR index_number IN 1..14 LOOP
        INSERT INTO email_triage.message (
            message_id, thread_id, received_at, is_live, state, category, reviewed_at
        ) VALUES (
            'burst-' || index_number, 'burst-thread-' || index_number,
            clock_timestamp() - interval '1 minute', true, 'finished',
            CASE WHEN index_number = 14 THEN 'personal_reply' ELSE 'payment_exception' END,
            clock_timestamp()
        );
        IF NOT email_triage.admit_message('burst-' || index_number)
        THEN RAISE EXCEPTION 'urgent burst wrongly filled ordinary queue capacity'; END IF;
    END LOOP;
    IF (SELECT count(*) FROM email_triage.thread_queue WHERE active AND urgent) <> 13
    THEN RAISE EXCEPTION 'urgent burst was capped'; END IF;
    IF NOT email_triage.dismiss_thread('burst-thread-1', 'burst-1')
    THEN RAISE EXCEPTION 'cleared label was not recorded'; END IF;
    IF email_triage.admit_message('burst-1')
    THEN RAISE EXCEPTION 'dismissed message reopened on replay'; END IF;
    INSERT INTO email_triage.message (
        message_id, thread_id, received_at, is_live, state, category, reviewed_at
    ) VALUES (
        'burst-1-followup', 'burst-thread-1', clock_timestamp() + interval '1 second',
        true, 'finished', 'payment_exception', clock_timestamp()
    );
    IF NOT email_triage.admit_message('burst-1-followup')
    THEN RAISE EXCEPTION 'new actionable reply did not reopen a dismissed thread'; END IF;

    INSERT INTO email_triage.message (message_id, thread_id, received_at, is_live)
    VALUES ('retry-me', 'retry-thread', clock_timestamp(), true);
    FOR index_number IN 1..3 LOOP
        SELECT * INTO claimed FROM email_triage.claim_message(interval '3 minutes');
        IF claimed.message_id IS DISTINCT FROM 'retry-me' OR claimed.attempt_count <> index_number
        THEN RAISE EXCEPTION 'wrong message or retry attempt'; END IF;
        IF NOT email_triage.complete_review('retry-me', claimed.claim_token, 'uncertain', 'model_request_retryable')
        THEN RAISE EXCEPTION 'worker could not record a retryable failure'; END IF;
        IF index_number < 3 THEN
            IF (SELECT available_at <= clock_timestamp() FROM email_triage.message WHERE message_id = 'retry-me')
                OR EXISTS (SELECT 1 FROM email_triage.claim_message(interval '3 minutes'))
            THEN RAISE EXCEPTION 'retry backoff was not enforced'; END IF;
            UPDATE email_triage.message SET available_at = clock_timestamp() WHERE message_id = 'retry-me';
        END IF;
    END LOOP;
    IF NOT EXISTS (SELECT 1 FROM email_triage.manual_review
                   WHERE message_id = 'retry-me' AND review_reason = 'model_request_retries_exhausted')
    THEN RAISE EXCEPTION 'exhausted retries were not visible in manual review'; END IF;

    INSERT INTO email_triage.message (
        message_id, thread_id, received_at, is_live, state, category, review_reason, reviewed_at
    ) VALUES (
        'deadline-today', 'deadline-thread', clock_timestamp(), true, 'finished', 'deadline', 'deadline_imminent', clock_timestamp()
    );
    IF NOT email_triage.admit_message('deadline-today', 1)
    THEN RAISE EXCEPTION 'today’s deadline did not bypass full ordinary capacity'; END IF;
    IF NOT EXISTS (SELECT 1 FROM email_triage.needs_attention WHERE message_id = 'deadline-today' AND urgent)
    THEN RAISE EXCEPTION 'today’s deadline did not retain urgent status'; END IF;
END;
$$;

ROLLBACK;

BEGIN;

DO $$
DECLARE
    batch uuid;
    claimed email_triage.message;
BEGIN
    INSERT INTO email_triage.message(message_id,thread_id,received_at,is_live)
    VALUES ('batch-old','batch-thread',clock_timestamp() - interval '1 day',false);
    batch := email_triage.begin_first_pass_batch();
    IF batch IS NULL OR email_triage.begin_first_pass_batch() IS NOT NULL
        OR EXISTS (SELECT 1 FROM email_triage.claim_message(interval '60 minutes'))
    THEN RAISE EXCEPTION 'First-pass batch did not retain exclusive ownership'; END IF;
    SELECT * INTO claimed FROM email_triage.claim_message(interval '4 minutes', true);
    IF claimed.message_id IS DISTINCT FROM 'batch-old' OR email_triage.end_first_pass_batch(batch)
    THEN RAISE EXCEPTION 'Cannot switch models with work in flight'; END IF;

    INSERT INTO email_triage.message(message_id,thread_id,received_at,is_live)
    VALUES ('batch-live','live-thread',clock_timestamp(),true),
           ('batch-waiting','waiting-thread',clock_timestamp() - interval '2 days',false);
    IF NOT email_triage.settle_first_pass(claimed.message_id,claimed.claim_token,false)
       OR EXISTS (SELECT 1 FROM email_triage.claim_message(interval '4 minutes', true))
    THEN RAISE EXCEPTION 'An arriving live message did not stop new first-pass claims'; END IF;
    IF NOT email_triage.end_first_pass_batch(batch) THEN RAISE EXCEPTION 'Could not hand off batch'; END IF;
    SELECT * INTO claimed FROM email_triage.claim_message(interval '60 minutes');
    IF claimed.message_id IS DISTINCT FROM 'batch-live'
    THEN RAISE EXCEPTION 'Live mail did not take priority after handoff'; END IF;
    IF NOT email_triage.complete_review('batch-live', claimed.claim_token, 'uncertain', 'model_request_retryable')
    THEN RAISE EXCEPTION 'Could not schedule the live retry'; END IF;
    IF EXISTS (SELECT 1 FROM email_triage.claim_message(interval '60 minutes'))
    THEN RAISE EXCEPTION 'Backlog claimed a slot during live retry backoff'; END IF;
    UPDATE email_triage.message SET available_at = clock_timestamp() WHERE message_id = 'batch-live';
    SELECT * INTO claimed FROM email_triage.claim_message(interval '60 minutes');
    IF claimed.message_id IS DISTINCT FROM 'batch-live' OR claimed.attempt_count <> 2
    THEN RAISE EXCEPTION 'Live retry did not take the next eligible slot'; END IF;
    IF NOT email_triage.complete_review('batch-live', claimed.claim_token, 'routine', '')
    THEN RAISE EXCEPTION 'Could not complete the live retry'; END IF;
    SELECT * INTO claimed FROM email_triage.claim_message(interval '60 minutes');
    IF claimed.message_id IS DISTINCT FROM 'batch-old'
    THEN RAISE EXCEPTION 'Backlog did not resume newest first after the live retry'; END IF;
END;
$$;

ROLLBACK;

BEGIN;

DO $$
DECLARE
    claimed email_triage.thread_queue;
BEGIN
    INSERT INTO email_triage.message (
        message_id, thread_id, received_at, is_live, state, category, reviewed_at
    ) VALUES
        ('label-test-message', 'label-test-thread', clock_timestamp() - interval '1 hour',
         true, 'finished', 'personal_reply', clock_timestamp());
    PERFORM email_triage.admit_message('label-test-message');
    SELECT * INTO claimed FROM email_triage.claim_label_threads();
    IF claimed.thread_id IS DISTINCT FROM 'label-test-thread'
        OR NOT email_triage.finish_label_sync(claimed.thread_id, claimed.message_id, claimed.label_sync_token, 'confirm', claimed.message_id, '90071992547409940')
    THEN RAISE EXCEPTION 'Gmail label confirmation was not recorded'; END IF;

    IF email_triage.finish_label_sync(claimed.thread_id, claimed.message_id, claimed.label_sync_token, 'dismiss', NULL, '90071992547409942')
    THEN RAISE EXCEPTION 'A repeated label claim could dismiss the thread'; END IF;

    UPDATE email_triage.thread_queue SET label_sync_after = clock_timestamp() WHERE thread_id = claimed.thread_id;
    SELECT * INTO claimed FROM email_triage.claim_label_threads();
    IF NOT email_triage.finish_label_sync(claimed.thread_id, claimed.message_id, claimed.label_sync_token, 'error', 'gmail_thread_unavailable', NULL)
    THEN RAISE EXCEPTION 'The label retry was not scheduled'; END IF;
    IF NOT EXISTS (SELECT 1 FROM email_triage.label_sync_failures WHERE thread_id = claimed.thread_id)
    THEN RAISE EXCEPTION 'A label fetch failure was hidden'; END IF;

    UPDATE email_triage.thread_queue SET label_sync_after = clock_timestamp() WHERE thread_id = claimed.thread_id;
    SELECT * INTO claimed FROM email_triage.claim_label_threads();
    IF NOT email_triage.finish_label_sync(claimed.thread_id, claimed.message_id, claimed.label_sync_token, 'dismiss', NULL, '90071992547409942')
    THEN RAISE EXCEPTION 'The label removal was not accepted'; END IF;
    IF EXISTS (SELECT 1 FROM email_triage.thread_queue WHERE thread_id = claimed.thread_id AND active)
    THEN RAISE EXCEPTION 'A missing previously confirmed label did not close the queue entry'; END IF;

    INSERT INTO email_triage.message (
        message_id, thread_id, received_at, is_live, state, category, reviewed_at, arrival_history_id
    ) VALUES
        ('label-test-pre-removal', 'label-test-thread', clock_timestamp() - interval '5 minutes',
         true, 'finished', 'deadline', clock_timestamp(), 90071992547409941),
        ('label-test-new', 'label-test-thread', clock_timestamp() - interval '1 minute',
         true, 'finished', 'deadline', clock_timestamp(), 90071992547409943);
    IF email_triage.admit_message('label-test-pre-removal')
    THEN RAISE EXCEPTION 'An actionable reply before the label removal reopened the thread'; END IF;
    IF NOT email_triage.admit_message('label-test-new')
    THEN RAISE EXCEPTION 'A new actionable message did not reopen the Gmail thread'; END IF;
    UPDATE email_triage.thread_queue SET label_sync_after = clock_timestamp() WHERE thread_id = claimed.thread_id;
    SELECT * INTO claimed FROM email_triage.claim_label_threads();
    IF claimed.message_id IS DISTINCT FROM 'label-test-new' OR claimed.label_review_id IS DISTINCT FROM 'label-test-message'
    THEN RAISE EXCEPTION 'Gmail label tracking lost the distinction between old and new action'; END IF;
END;
$$;

ROLLBACK;

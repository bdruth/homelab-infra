const [postgresId, ...options] = process.argv.slice(2);
if (!postgresId || options.some(option => !['--processing-failures', '--label-sync'].includes(option))) {
  throw new Error('Pass the triage PostgreSQL credential ID, optionally followed by --processing-failures or --label-sync.');
}
const failuresOnly = options.includes('--processing-failures');
const labelSync = options.includes('--label-sync');
const name = failuresOnly ? 'Email triage - inspect processing failures' : 'Email triage - show the shadow queue';
const openName = failuresOnly ? 'Open processing failures' : 'Open the shadow review';
const queryName = failuresOnly ? 'Show processing failures and counts' : 'Show queue and review health';
const failureCounts = `COALESCE((
    SELECT jsonb_object_agg(review_reason, total)
    FROM (SELECT review_reason, count(*) AS total FROM email_triage.processing_failures GROUP BY review_reason) p
  ), '{}'::jsonb)`;
const labelFailures = labelSync ? `,
  COALESCE((
    SELECT jsonb_object_agg(label_sync_error, total)
    FROM (SELECT label_sync_error, count(*) AS total FROM email_triage.label_sync_failures GROUP BY label_sync_error) l
  ), '{}'::jsonb) AS label_sync_failure_counts` : '';

const nodes = [
  { id: 'open', name: openName, type: 'n8n-nodes-base.manualTrigger',
    typeVersion: 1, position: [0, 0], parameters: {} },
  { id: 'review', name: queryName, type: 'n8n-nodes-base.postgres',
    typeVersion: 2.6, position: [250, 0], credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } },
    parameters: { operation: 'executeQuery', options: {}, query: failuresOnly ? `
SELECT ${failureCounts} AS processing_failure_counts,
  COALESCE((
    SELECT jsonb_agg(f ORDER BY f.reviewed_at DESC)
    FROM (
      SELECT review_reason, reviewed_at,
        CASE WHEN thread_id ~ '^[A-Za-z0-9_-]+$'
             THEN 'https://mail.google.com/mail/#all/' || thread_id END AS gmail_link
      FROM email_triage.processing_failures
      ORDER BY reviewed_at DESC LIMIT 25
    ) f
  ), '[]'::jsonb) AS most_recent_processing_failures${labelFailures}
` : `
SELECT
  COALESCE((
    SELECT jsonb_agg(q ORDER BY q.urgent DESC, q.received_at DESC)
    FROM (
      SELECT thread_id, category, urgent, received_at,
          CASE WHEN thread_id ~ '^[A-Za-z0-9_-]+$'
               THEN 'https://mail.google.com/mail/#all/' || thread_id END AS gmail_link
      FROM email_triage.needs_attention ORDER BY urgent DESC, received_at DESC
    ) q
  ), '[]'::jsonb) AS needs_attention,
  COALESCE((
    SELECT jsonb_agg(r ORDER BY r.reviewed_at DESC)
    FROM (
      SELECT thread_id, message_id, review_reason, reviewed_at,
          CASE WHEN thread_id ~ '^[A-Za-z0-9_-]+$'
               THEN 'https://mail.google.com/mail/#all/' || thread_id END AS gmail_link
      FROM email_triage.manual_review AS m
      WHERE NOT EXISTS (
        SELECT 1 FROM email_triage.processing_failures AS f WHERE f.message_id = m.message_id
      )
      ORDER BY reviewed_at DESC LIMIT 25
    ) r
  ), '[]'::jsonb) AS manual_review,
  (SELECT count(*) FROM email_triage.manual_review)
    - (SELECT count(*) FROM email_triage.processing_failures) AS manual_review_count,
  ${failureCounts} AS processing_failure_counts,
  (SELECT min(reviewed_at) FROM email_triage.processing_failures) AS oldest_processing_failure,
  COALESCE((
    SELECT jsonb_agg(a ORDER BY a.reviewed_at DESC)
    FROM (SELECT * FROM email_triage.shadow_alert_candidates ORDER BY reviewed_at DESC LIMIT 25) a
  ), '[]'::jsonb) AS shadow_alert_candidates,
  (SELECT to_jsonb(h) FROM email_triage.health h) AS health${labelFailures}
` },
  },
];
const connections = {
  [openName]: { main: [[{ node: queryName, type: 'main', index: 0 }]] },
};
const settings = {
  executionOrder: 'v1',
  saveDataErrorExecution: 'none',
  saveDataSuccessExecution: 'none',
  saveExecutionProgress: false,
  saveManualExecutions: false,
};
console.log(JSON.stringify({ name, nodes, connections, settings }, null, 2));

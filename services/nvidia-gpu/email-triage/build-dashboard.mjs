import { randomUUID } from 'node:crypto';

const [postgresId, loginId] = process.argv.slice(2);
if (!postgresId || !loginId) throw new Error('Pass PostgreSQL and dashboard Basic Auth credential IDs.');

// Optional sections read relations that only exist once the label and archive rollout is
// applied to the ledger. query_to_xml runs its text only when the CASE branch is taken, so a
// missing relation yields NULL instead of failing the whole page.
const optional = (relation, select) => `CASE WHEN to_regclass('email_triage_rollout.${relation}') IS NOT NULL
    THEN (xpath('/row/v/text()', query_to_xml($q$${select}$q$, true, true, '')))[1]::text END`;
const query = `
SELECT now() AS snapshot,
  (SELECT to_jsonb(h) FROM email_triage_rollout.health h) AS health,
  ${optional('inbox_archive_health', 'SELECT to_jsonb(a)::text AS v FROM email_triage_rollout.inbox_archive_health a')}::jsonb AS archive,
  (SELECT count(*) FROM email_triage_rollout.alert WHERE state = 'sent') AS alerts_sent,
  ${optional('label_sync_failures', 'SELECT count(*)::text AS v FROM email_triage_rollout.label_sync_failures')}::int AS label_failures,
  ${optional('workflow_failure', `SELECT count(*)::text AS v FROM email_triage_rollout.workflow_failure
   WHERE recorded_at >= now() - interval '24 hours'`)}::int AS workflow_failures,
  (SELECT count(*) FROM email_triage_rollout.message
   WHERE is_live AND reviewed_at >= now() - interval '24 hours') AS reviewed_today,
  (SELECT count(*) FROM email_triage_rollout.message) AS total_messages,
  (SELECT max(received_at) FROM email_triage_rollout.message) AS newest_message,
  coalesce((SELECT jsonb_agg(q ORDER BY urgent DESC, received_at DESC)
    FROM email_triage_rollout.needs_attention q), '[]') AS attention,
  coalesce((SELECT jsonb_agg(r ORDER BY r.is_live DESC, r.received_at DESC, r.message_id)
    FROM (SELECT r.*, m.is_live, f.message_id IS NOT NULL AS failed
      FROM email_triage_rollout.manual_review r
      JOIN email_triage_rollout.message m USING (message_id)
      LEFT JOIN email_triage_rollout.processing_failures f USING (message_id)) r), '[]') AS exceptions
`;

function renderDashboard(data) {
  const h = data.health;
  const archive = data.archive;
  const known = value => value !== null && value !== undefined;
  const escape = text => String(text ?? '').replace(/[&<>"']/g, char =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[char]);
  const count = value => Number(value ?? 0).toLocaleString('en-US');
  const dateTime = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Chicago', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  });
  const date = value => value && Number.isFinite(Date.parse(value)) ? dateTime.format(new Date(value)) : '—';
  const categories = {
    personal_reply: 'Personal reply', deadline: 'Deadline', payment_exception: 'Payment exception',
    possible_compromise: 'Possible account compromise',
    older_candidate_needs_verification: 'Current status unclear',
    unmatched_evidence: 'Could not verify the quoted evidence',
    missing_plain_text: 'No usable message text',
    incomplete_window_coverage: 'Could not review the full message',
    model_uncertain: 'Model uncertain',
    model_request_retries_exhausted: 'Model request retries exhausted',
  };
  const gmail = id => /^[A-Za-z0-9_-]+$/.test(id ?? '')
    ? '<a href="https://mail.google.com/mail/#all/' + id
      + '" target="_blank" rel="noopener noreferrer">Open in Gmail <span aria-hidden="true">↗</span></a>'
    : 'Gmail link unavailable';
  const failures = data.exceptions.filter(item => item.failed);
  const uncertain = data.exceptions.filter(item => !item.failed);
  const queued = Number(h.live_pending);
  const checkpointMinutes = h.last_live_checkpoint
    ? (Date.parse(data.snapshot) - Date.parse(h.last_live_checkpoint)) / 60000
    : Infinity;
  const status = checkpointMinutes > 10 ? 'Gmail intake needs checking' : queued ? 'New mail in review' : 'New mail caught up';
  const stats = [
    known(h.backfill_captured)
      ? ['Backlog accounted for', count(h.backfill_accounted) + ' / ' + count(h.backfill_captured)]
      : ['Backlog waiting', count(h.backfill_pending)],
    ['New mail reviewed in 24h', count(data.reviewed_today)],
    ['New mail waiting', count(queued)],
    known(archive) ? ['Routine messages archived', count(archive.archived)]
      : ['Messages in the ledger', count(data.total_messages)],
  ];
  const ops = [
    known(data.workflow_failures) ? count(data.workflow_failures) + ' recorded workflow failures in 24h'
      : 'Workflow failure tracking unavailable',
    'Gmail checkpoint ' + date(h.last_live_checkpoint),
    'Newest message ' + date(data.newest_message),
    known(archive) ? count(archive.remaining) + ' archives pending' : 'Archiving not set up',
    known(data.label_failures) ? count(data.label_failures) + ' label errors' : 'Label sync not set up',
    count(data.alerts_sent) + ' pushes accepted · ' + count(h.alerts_to_inspect) + ' to inspect',
  ];
  const table = (items, isException) => items.length ? `
    <table><thead><tr><th scope="col">${isException ? 'Reason' : 'Category'}</th>
    <th scope="col">Received</th><th scope="col">Conversation</th></tr></thead>
    <tbody>${items.map(item => {
      const code = isException ? item.review_reason : item.category;
      const detail = categories[code] ?? String(code ?? 'Unknown').replaceAll('_', ' ');
      const origin = isException ? (item.is_live ? 'New mail' : 'Backlog') : item.urgent ? 'Urgent' : '';
      return '<tr><td>' + escape(detail) + (origin ? '<small>' + origin + '</small>' : '') + '</td><td>'
       + escape(date(item.received_at)) + '</td><td>' + gmail(item.thread_id) + '</td></tr>';
    }).join('')}</tbody></table>` : '<p class="empty">No items.</p>';
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>Gmail triage</title>
<style>
:root{color-scheme:light dark;--bg:#eef3f1;--paper:#fff;--text:#15332c;--muted:#435f56;--line:#d8e3de;--accent:#075b47}
@media(prefers-color-scheme:dark){:root{--bg:#11201c;--paper:#1a3029;--text:#f2fbf7;--muted:#bdd0c7;--line:#36534a;--accent:#8be5bd}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif}
main{width:min(100% - 32px,1040px);margin:0 auto;padding:36px 0 44px}header{display:flex;justify-content:space-between;align-items:end;gap:18px;flex-wrap:wrap}
h1{font:650 clamp(2.2rem,6vw,4.1rem)/1.02 Georgia,serif;letter-spacing:-.045em;margin:0 0 9px}h2{margin:0;font-size:1.09rem}p{margin:0}
.muted,small,th{color:var(--muted)}a{color:var(--accent);text-underline-offset:3px}a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:24px 0 13px}
.stat,.panel{background:var(--paper);border:1px solid var(--line);border-radius:13px}.stat{padding:14px}.stat strong{display:block;font-size:clamp(1.08rem,3vw,1.58rem);white-space:nowrap}
.stat span{display:block;color:var(--muted);font-size:.85rem}.ops{display:flex;gap:8px 20px;flex-wrap:wrap;color:var(--muted);font-size:.86rem;margin-bottom:22px}
.panel{overflow:hidden;margin-bottom:12px}.panel-title,summary{padding:14px 16px}summary{cursor:pointer}summary h2{display:inline}.panel-title{display:flex;gap:10px 20px;justify-content:space-between;flex-wrap:wrap}
.guide{padding:0 16px 12px;color:var(--muted);font-size:.9rem}table{width:100%;border-collapse:collapse;text-align:left}th,td{padding:10px 16px;border-top:1px solid var(--line);overflow-wrap:anywhere}th{font-size:.82rem}td{font-size:.93rem}td small{display:block}.empty{padding:12px 16px;border-top:1px solid var(--line)}
footer{font-size:.85rem;color:var(--muted);margin-top:20px}
@media(max-width:600px){main{padding-top:23px}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}th,td{padding:9px 8px}.panel-title,summary{padding:12px}}
</style></head><body><main>
<header><div><h1>Gmail triage</h1><p>${escape(status)}</p></div><p class="muted">Updated ${escape(date(data.snapshot))}</p></header>
<div class="stats">${stats.map(([label,value]) => '<div class="stat"><strong>' + escape(value)
  + '</strong><span>' + escape(label) + '</span></div>').join('')}</div>
<section class="panel"><div class="panel-title"><h2>Needs Attention · ${count(data.attention.length)}</h2>
<a href="https://mail.google.com/mail/#label/Needs%20Attention" target="_blank" rel="noopener noreferrer">Open Gmail label ↗</a></div>
${table(data.attention, false)}</section>
<details class="panel"><summary><h2>Separate review · ${count(uncertain.length)}</h2></summary>
<p class="guide">The workflow could not determine whether these messages still need action. New mail appears first.</p>${table(uncertain, true)}</details>
<section aria-labelledby="pipeline-heading">
<h2 id="pipeline-heading">Pipeline health</h2>
<div class="ops">${ops.map(item => '<span>' + escape(item) + '</span>').join('')}</div>
<details class="panel" open><summary><h2>Processing failures · ${count(failures.length)}</h2></summary>
<p class="guide">The workflow could not complete these reviews. New mail appears first.</p>${table(failures, true)}</details>
</section>
<footer>Refresh this page for current counts. Gmail actions leave the original review record in place.</footer>
</main></body></html>`;
}

const node = (name, type, typeVersion, position, parameters, extra = {}) => ({
  id: randomUUID(), name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const hook = node('Open dashboard', 'webhook', 2.2, [0, 0], {
  httpMethod: 'GET', path: 'gmail-triage', authentication: 'basicAuth', responseMode: 'responseNode', options: {},
}, { webhookId: randomUUID(), credentials: { httpBasicAuth: { id: loginId, name: 'Gmail triage dashboard login' } } });
const read = node('Read triage metadata', 'postgres', 2.6, [240, 0],
  { operation: 'executeQuery', query, options: {} },
  { credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } }, onError: 'continueErrorOutput' });
const render = node('Render dashboard', 'code', 2, [480, 0], {
  mode: 'runOnceForAllItems', jsCode: renderDashboard.toString() + '\nreturn [{json:{html:renderDashboard($input.first().json)}}];',
}, { onError: 'continueErrorOutput' });
const headers = { entries: [
  { name: 'Content-Type', value: 'text/html; charset=utf-8' },
  { name: 'Cache-Control', value: 'private, no-store' },
  { name: 'Referrer-Policy', value: 'no-referrer' },
  { name: 'X-Content-Type-Options', value: 'nosniff' },
] };
const display = node('Show dashboard', 'respondToWebhook', 1.5, [720, 0], {
  respondWith: 'text', responseBody: '={{ $json.html }}', options: { responseCode: 200, responseHeaders: headers },
});
const error = node('Show unavailable page', 'respondToWebhook', 1.5, [720, 220], {
  respondWith: 'text', responseBody: '<title>Gmail triage unavailable</title><h1>Dashboard unavailable</h1><p>Refresh to try again.</p>',
  options: { responseCode: 503, responseHeaders: headers },
});
const edge = target => ({ node: target.name, type: 'main', index: 0 });
const connections = {
  [hook.name]: { main: [[edge(read)]] },
  [read.name]: { main: [[edge(render)], [edge(error)]] },
  [render.name]: { main: [[edge(display)], [edge(error)]] },
};
const settings = {
  executionOrder: 'v1', executionTimeout: 25, saveDataErrorExecution: 'none', saveDataSuccessExecution: 'none',
  saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({ name: 'Email triage - dashboard', nodes: [hook, read, render, display, error], connections, settings }));

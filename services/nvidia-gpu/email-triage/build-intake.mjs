import { rolloutErrorSettings } from './rollout-error-settings.mjs';
import { planIntake, unpackPage } from './intake.mjs';

const [stream, gmailId, postgresId] = process.argv.slice(2);
if (!['live', 'backfill'].includes(stream) || !gmailId || !postgresId) {
  throw new Error('Pass live or backfill, followed by Gmail read-only OAuth and triage PostgreSQL credential IDs.');
}
const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: `n8n-nodes-base.${type}`, typeVersion, position, parameters, ...extra,
});
const pg = (id, name, at, query, queryReplacement) => node(id, name, 'postgres', 2.6, at,
  { operation: 'executeQuery', query, options: { queryReplacement } },
  { credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } } },
);
const gmail = (id, name, at, url, options) => node(id, name, 'httpRequest', 4.2, at, {
  method: 'GET', url, authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api',
  options: { redirect: { redirect: { followRedirects: false } }, timeout: 20000, ...options },
}, { credentials: { oAuth2Api: { id: gmailId, name: 'Gmail triage read-only' } } });
const code = (id, name, at, jsCode) => node(id, name, 'code', 2, at, { mode: 'runOnceForAllItems', jsCode });
const edge = name => ({ node: name, type: 'main', index: 0 });
const nodes = [
  node('manual', 'Run one page', 'manualTrigger', 1, [0, 0], {}),
  node('schedule', 'Poll Gmail', 'scheduleTrigger', 1.2, [0, 160],
    { rule: { interval: [{ field: 'minutes', minutesInterval: stream === 'live' ? 2 : 1 }] } }),
  pg('checkpoint', 'Read previous cursor', [230, 0],
    'SELECT (SELECT cursor_value FROM email_triage.checkpoint WHERE stream = $1) AS cursor',
    `={{ [${JSON.stringify(stream)}] }}`),
  code('plan', 'Plan Gmail request', [460, 0], `
${planIntake.toString()}
const plan = planIntake(${JSON.stringify(stream)}, $input.first().json.cursor);
return plan ? [{json: plan}] : [];
`),
  gmail('page', 'Fetch Gmail page', [690, 0], '={{ $json.url }}',
    { response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } }),
  code('unpack', 'Extract unique message IDs', [920, 0], `
${unpackPage.toString()}
const response = $input.first().json;
if (!Number.isInteger(response.statusCode)) throw new Error('Missing Gmail HTTP status.');
const page = unpackPage($('Plan Gmail request').first().json, response.body, response.statusCode);
return page.ids.length
  ? page.ids.map(id => ({json: {id}}))
  : [{json: {empty: true, stream: page.stream, expected: page.expected, next: page.next, messages: []}}];
`),
  node('ids', 'Page has message IDs', 'if', 2.2, [1150, 0], {
    conditions: {
      options: { caseSensitive: true, typeValidation: 'strict', version: 2 },
      conditions: [{ id: 'has-id', leftValue: '={{ !!$json.id }}', operator: { type: 'boolean', operation: 'true', singleValue: true } }],
      combinator: 'and',
    },
    options: {},
  }),
  gmail('metadata', 'Fetch Gmail message metadata', [1380, -130],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + encodeURIComponent($json.id) + "?format=metadata&fields=id,threadId,internalDate,labelIds" }}',
    { response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } }),
  code('stage', 'Stage metadata for atomic enqueue', [1610, -130], `
${unpackPage.toString()}
const response = $('Fetch Gmail page').first().json;
const page = unpackPage($('Plan Gmail request').first().json, response.body, response.statusCode);
const replies = $input.all();
if (replies.length !== page.ids.length) throw new Error('Incomplete Gmail metadata batch.');
const messages = [];
for (const [index, {json: response}] of replies.entries()) {
  const id = page.ids[index];
  const m = response.body;
  if (response.statusCode === 404) {
    if (page.snapshot) messages.push({message_id: id, snapshot_status: 'message_removed_before_metadata'});
    continue;
  }
  if (response.statusCode !== 200 || !m || m.id !== id || typeof m.threadId !== 'string'
      || typeof m.internalDate !== 'string' || !/^[0-9]{1,15}$/.test(m.internalDate)
      || (m.labelIds !== undefined && !Array.isArray(m.labelIds))) {
    const status = Number.isInteger(response.statusCode) ? response.statusCode : 'missing';
    throw new Error('Gmail metadata incomplete (HTTP status ' + status + '); cursor retained.');
  }
  // Gmail omits labelIds when a message has no labels, so it is not in the Inbox.
  const labels = m.labelIds ?? [];
  if (!labels.includes('INBOX') || labels.some(label => ['SPAM','TRASH','DRAFT'].includes(label))) {
    if (page.snapshot) messages.push({message_id: m.id, snapshot_status: 'outside_inbox_before_metadata'});
    continue;
  }
  const received = Number(m.internalDate);
  messages.push({message_id: m.id, thread_id: m.threadId,
    received_at: new Date(received).toISOString(),
    is_live: page.liveCandidates && received >= page.activationMs,
    arrival_history_id: Object.hasOwn(page.arrivalHistory, id) ? page.arrivalHistory[id] : undefined,
    snapshot_status: page.snapshot ? 'queued' : undefined,
  });
}
return [{json: {stream: page.stream, expected: page.expected, next: page.next, messages}}];
`),
  pg('commit', 'Enqueue messages and advance cursor', [1840, 0],
    "SELECT email_triage.enqueue_page($1, NULLIF($2, ''), $3, $4::jsonb) AS committed",
    '={{ [$json.stream, $json.expected ?? "", $json.next, JSON.stringify($json.messages)] }}'),
];
const connections = Object.fromEntries([
  ['Run one page', 'Read previous cursor'],
  ['Poll Gmail', 'Read previous cursor'],
  ['Read previous cursor', 'Plan Gmail request'],
  ['Plan Gmail request', 'Fetch Gmail page'],
  ['Fetch Gmail page', 'Extract unique message IDs'],
  ['Extract unique message IDs', 'Page has message IDs'],
  ['Fetch Gmail message metadata', 'Stage metadata for atomic enqueue'],
  ['Stage metadata for atomic enqueue', 'Enqueue messages and advance cursor'],
].map(([from, to]) => [from, { main: [[edge(to)]] }]));
connections['Page has message IDs'] = {
  main: [[edge('Fetch Gmail message metadata')], [edge('Enqueue messages and advance cursor')]],
};
const settings = {
  executionOrder: 'v1',
  executionTimeout: 110,
  ...rolloutErrorSettings(),
  saveDataSuccessExecution: 'none',
  saveExecutionProgress: false,
  saveManualExecutions: false,
  timezone: 'America/Chicago',
};
console.log(JSON.stringify({name: 'Email triage - Gmail ' + stream + ' intake', nodes, connections, settings}, null, 2));

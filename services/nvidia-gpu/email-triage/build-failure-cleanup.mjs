import { rolloutErrorSettings } from './rollout-error-settings.mjs';
// Close unresolved reviews (processing failures and separate review) for messages that are no longer in the Inbox.
const [readCredentialId, postgresId, schema = 'email_triage'] = process.argv.slice(2);
if (!readCredentialId || !postgresId || !/^[a-z][a-z0-9_]*$/.test(schema)) {
  throw new Error('Pass the Gmail read and PostgreSQL credential IDs, optionally followed by the ledger schema.');
}

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const pg = (id, name, position, query, options = {}) => node(id, name, 'postgres', 2.6, position,
  {operation: 'executeQuery', query, options},
  {credentials: {postgres: {id: postgresId, name: 'Email triage ledger'}}});
const code = (id, name, position, jsCode) => node(id, name, 'code', 2, position, {jsCode});

const nodes = [
  node('manual', 'Check reviews now', 'manualTrigger', 1, [0, 0], {}),
  node('schedule', 'Check reviews every 15 minutes', 'scheduleTrigger', 1.2, [0, 160],
    {rule: {interval: [{field: 'minutes', minutesInterval: 15}]}}),
  // Random order so that reviews still in the Inbox cannot keep others from being checked.
  pg('list', 'List unresolved reviews', [220, 0],
    `SELECT message_id FROM ${schema}.manual_review ORDER BY random() LIMIT 100`),
  code('rows', 'Keep review rows', [440, 0],
    "return $input.all().filter(item => typeof item.json.message_id === 'string');"),
  node('read', 'Read current message labels', 'httpRequest', 4.2, [660, 0], {
    url: '={{ "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + encodeURIComponent($json.message_id)'
      + ' + "?format=minimal&fields=id,labelIds" }}',
    authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api',
    options: {
      redirect: {redirect: {followRedirects: false}}, timeout: 12000,
      batching: {batch: {batchSize: 5, batchInterval: 250}},
      response: {response: {fullResponse: true, neverError: true, responseFormat: 'json'}},
    },
  }, {
    credentials: {oAuth2Api: {id: readCredentialId, name: 'Gmail triage read-only'}},
    // A failed read leaves the review in place for the next run.
    onError: 'continueRegularOutput',
  }),
  code('select', 'Select messages that left the Inbox', [880, 0], `
const reviews = $('Keep review rows').all();
return $input.all().flatMap(({json: response}, index) => {
  const id = reviews[index].json.message_id;
  if (response.statusCode === 404) return [{json: {id, outcome: 'gmail_message_removed'}}];
  if (response.statusCode !== 200 || response.body?.id !== id) return [];
  // Gmail omits labelIds when a message has no labels.
  const labels = response.body.labelIds ?? [];
  if (!Array.isArray(labels)) return [];
  const inInbox = labels.includes('INBOX') && !labels.some(label => ['SPAM', 'TRASH', 'DRAFT'].includes(label));
  return inInbox ? [] : [{json: {id, outcome: 'outside_inbox'}}];
});`),
  pg('close', 'Close those reviews', [1100, 0],
    `UPDATE ${schema}.message SET category = 'routine', review_reason = $2 `
      + `WHERE message_id = $1 AND state = 'finished' AND category = 'uncertain'`,
    {queryBatching: 'independently', queryReplacement: '={{ [$json.id, $json.outcome] }}'}),
];

const edge = name => ({main: [[{node: name, type: 'main', index: 0}]]});
const connections = Object.fromEntries([
  ['Check reviews now', 'List unresolved reviews'],
  ['Check reviews every 15 minutes', 'List unresolved reviews'],
  ['List unresolved reviews', 'Keep review rows'],
  ['Keep review rows', 'Read current message labels'],
  ['Read current message labels', 'Select messages that left the Inbox'],
  ['Select messages that left the Inbox', 'Close those reviews'],
].map(([from, to]) => [from, edge(to)]));

const settings = {
  executionOrder: 'v1', executionTimeout: 90, timezone: 'America/Chicago',
  ...rolloutErrorSettings(), saveDataSuccessExecution: 'none',
  saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({name: 'Email triage - close reviews that left the Inbox', nodes, connections, settings}));

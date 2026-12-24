import { rolloutErrorSettings } from './rollout-error-settings.mjs';
const [readCredentialId, writeCredentialId, postgresId] = process.argv.slice(2);
if (!readCredentialId || !writeCredentialId || readCredentialId === writeCredentialId || !postgresId) {
  throw new Error('Pass separate Gmail read and label writer credential IDs, and the PostgreSQL credential ID.');
}

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const pg = (id, name, position, query, options = {}) => node(id, name, 'postgres', 2.6, position,
  {operation: 'executeQuery', query, options},
  {credentials: {postgres: {id: postgresId, name: 'Email triage ledger'}}});
const gmail = (id, name, position, method, suffix, credentialId, parameters = {}) =>
  node(id, name, 'httpRequest', 4.2, position, {
    url: '={{ "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + encodeURIComponent('
      + "$('Claim routine messages').item.json.message_id" + ') + ' + JSON.stringify(suffix) + ' }}',
    method, authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api', ...parameters,
    options: {
      redirect: {redirect: {followRedirects: false}}, timeout: 12000,
      batching: {batch: {batchSize: 5, batchInterval: 250}},
      response: {response: {fullResponse: true, neverError: true, responseFormat: 'json'}},
    },
  }, {
    credentials: {oAuth2Api: {id: credentialId,
      name: method === 'GET' ? 'Gmail triage read-only' : 'Gmail triage label writer'}},
    // Pass an error item to the ledger so the same message can be retried.
    onError: 'continueRegularOutput',
  });

const claim = "$('Claim routine messages').item.json";
const valid = '$json.statusCode === 200 && $json.body?.id === ' + claim + '.message_id';
const canArchive = valid + ' && Array.isArray($json.body.labelIds) && $json.body.labelIds.includes("INBOX")'
  + ' && !$json.body.labelIds.some(label => ["SPAM", "TRASH", "DRAFT"].includes(label))';
const status = 'Number.isInteger($json.statusCode) ? $json.statusCode : 0';
const record = (id, name, position, outcome) => pg(id, name, position,
  'SELECT email_triage.finish_inbox_archive($1, $2::uuid, $3, $4::integer) AS committed',
  {queryBatching: 'independently',
    queryReplacement: '={{ [' + claim + '.message_id, ' + claim + '.token, ' + outcome + ', ' + status + '] }}'});

const nodes = [
  node('manual', 'Archive one batch', 'manualTrigger', 1, [0, 0], {}),
  node('schedule', 'Archive routine mail each minute', 'scheduleTrigger', 1.2, [0, 160],
    {rule: {interval: [{field: 'minutes', minutesInterval: 1}]}}),
  pg('claim', 'Claim routine messages', [220, 0],
    'SELECT * FROM email_triage.claim_inbox_archive(24)'),
  gmail('read', 'Read current message labels', [440, 0], 'GET',
    '?format=minimal&fields=id,labelIds', readCredentialId),
  node('eligible', 'Still in the Inbox', 'if', 2.2, [660, 0], {
    conditions: {options: {caseSensitive: true, typeValidation: 'strict', version: 2}, combinator: 'and',
      conditions: [{id: 'inbox', leftValue: '={{ ' + canArchive + ' }}',
        operator: {type: 'boolean', operation: 'true', singleValue: true}}]}, options: {},
  }),
  gmail('archive', 'Remove only the Inbox label', [880, -100], 'POST', '/modify?fields=id,labelIds',
    writeCredentialId, {sendBody: true, specifyBody: 'json', jsonBody: '{"removeLabelIds":["INBOX"]}'}),
  record('confirm', 'Record archive result', [1100, -100], valid
    + ' && !($json.body.labelIds ?? []).includes("INBOX")'
    + ' && $("Read current message labels").item.json.body.labelIds'
    + '.every(label => label === "INBOX" || ($json.body.labelIds ?? []).includes(label))'
    + ' ? "archived" : $json.statusCode === 404 ? "unavailable" : "retry"'),
  record('skip', 'Record skipped message or retry', [880, 120],
    valid + ' ? "outside_inbox" : $json.statusCode === 404 ? "unavailable" : "retry"'),
];

const edge = name => ({node: name, type: 'main', index: 0});
const connections = Object.fromEntries([
  ['Archive one batch', 'Claim routine messages'],
  ['Archive routine mail each minute', 'Claim routine messages'],
  ['Claim routine messages', 'Read current message labels'],
  ['Read current message labels', 'Still in the Inbox'],
  ['Remove only the Inbox label', 'Record archive result'],
].map(([from, to]) => [from, {main: [[edge(to)]]}]));
connections['Still in the Inbox'] = {main: [
  [edge('Remove only the Inbox label')],
  [edge('Record skipped message or retry')],
]};

const settings = {
  executionOrder: 'v1', executionTimeout: 90, timezone: 'America/Chicago',
  ...rolloutErrorSettings(), saveDataSuccessExecution: 'none',
  saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({name: 'Email triage - archive reviewed routine mail', nodes, connections, settings}));

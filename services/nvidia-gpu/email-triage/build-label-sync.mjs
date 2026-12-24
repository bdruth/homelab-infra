import { rolloutErrorSettings } from './rollout-error-settings.mjs';
import { planLabelSync, reconcileLabelRemoval } from './label-sync.mjs';

const [readCredentialId, writeCredentialId, postgresId, labelId] = process.argv.slice(2);
if (!readCredentialId || !writeCredentialId || readCredentialId === writeCredentialId
    || !postgresId || !/^Label_\d+$/.test(labelId ?? '')) {
  throw new Error('Pass separate Gmail read and label-write credential IDs, PostgreSQL credential ID, and a custom Gmail label ID.');
}

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const pg = (id, name, at, query, options = {}) => node(id, name, 'postgres', 2.6, at,
  {operation: 'executeQuery', query, options},
  {credentials: {postgres: {id: postgresId, name: 'Email triage ledger'}}});
const code = (id, name, at, jsCode) => node(id, name, 'code', 2, at, {mode: 'runOnceForEachItem', jsCode});
const whenAction = (id, name, at, action) => node(id, name, 'if', 2.2, at, {
  conditions: {options: {caseSensitive: true, typeValidation: 'strict', version: 2}, combinator: 'and',
    conditions: [{id, leftValue: '={{ $json.action }}', rightValue: action, operator: {type: 'string', operation: 'equals'}}]},
  options: {},
});
const gmail = (id, name, at, url, method, credentialId, parameters = {}) => node(id, name, 'httpRequest', 4.2, at, {
  url, method, authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api', ...parameters,
  options: {redirect: {redirect: {followRedirects: false}}, timeout: 20000,
    response: {response: {fullResponse: true, neverError: true, responseFormat: 'json'}}},
}, {
  credentials: {oAuth2Api: {id: credentialId, name: credentialId === readCredentialId ? 'Gmail triage read-only' : 'Gmail label writer'}},
  onError: 'continueRegularOutput',
});
const nodes = [
  node('manual', 'Reconcile labels once', 'manualTrigger', 1, [0, 0], {}),
  node('schedule', 'Reconcile labels each minute', 'scheduleTrigger', 1.2, [0, 160],
    {rule: {interval: [{field: 'minutes', minutesInterval: 1}]}}),
  pg('claim', 'Claim active threads', [230, 0], `SELECT q.thread_id, q.message_id, q.label_anchor_id, q.label_sync_token,
    q.label_history_id::text, q.dismissed_history_id::text, m.arrival_history_id::text,
    (SELECT cursor_value::jsonb->>'historyId' FROM email_triage.checkpoint
      WHERE stream = 'live' AND cursor_value LIKE '{%') AS mailbox_history_id
    FROM email_triage.claim_label_threads() q JOIN email_triage.message m USING (message_id)`),
  gmail('check', 'Read current Gmail labels', [460, 0],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/threads/" + encodeURIComponent($json.thread_id) + "?format=minimal&fields=id,historyId,messages(id,labelIds)" }}',
    'GET', readCredentialId),
  code('plan', 'Plan label reconciliation', [690, 0], `
${planLabelSync.toString()}
const thread = $('Claim active threads').item.json;
const result = planLabelSync(thread, $json, ${JSON.stringify(labelId)});
return {json: {...result, thread_id: thread.thread_id, message_id: thread.message_id, token: thread.label_sync_token}};
`),
  whenAction('history', 'Need Gmail label history', [920, 0], 'history'),
  gmail('read-history', 'Read label removal history', [1150, -180],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/history?historyTypes=labelRemoved&maxResults=500&fields=historyId,nextPageToken,history(id,labelsRemoved(message(id,threadId),labelIds))&startHistoryId=" + encodeURIComponent($json.reopenedFrom ?? $("Claim active threads").item.json.label_history_id) }}',
    'GET', readCredentialId),
  code('reconcile-history', 'Compare removal with arrival order', [1380, -180], `
${reconcileLabelRemoval.toString()}
const thread = $('Claim active threads').item.json;
const {historyId, reopenedFrom} = $('Plan label reconciliation').item.json;
const result = reconcileLabelRemoval(thread, historyId, $json, ${JSON.stringify(labelId)}, reopenedFrom);
return {json: {...result, thread_id: thread.thread_id, message_id: thread.message_id, token: thread.label_sync_token}};
`),
  whenAction('apply', 'Should add Needs Attention', [1610, 0], 'apply'),
  gmail('modify', 'Add the approved Needs Attention label', [1840, -130],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/threads/" + encodeURIComponent($json.thread_id) + "/modify?fields=id,historyId,messages(id,labelIds)" }}',
    'POST', writeCredentialId, {sendBody: true, specifyBody: 'json', jsonBody: JSON.stringify({addLabelIds: [labelId]})}),
  code('confirm', 'Verify the added label', [2070, -130], `
${planLabelSync.toString()}
const thread = $('Claim active threads').item.json;
const result = planLabelSync(thread, $json, ${JSON.stringify(labelId)});
const verified = result.action === 'confirm' ? result : {action: 'error', reason: 'gmail_label_write_unconfirmed'};
return {json: {...verified, thread_id: thread.thread_id, message_id: thread.message_id, token: thread.label_sync_token}};
`),
  pg('record', 'Record label state', [2300, 0],
    'SELECT email_triage.finish_label_sync($1, $2, $3::uuid, $4, NULLIF($5, \'\'), NULLIF($6, \'\')) AS committed',
    {queryReplacement: '={{ [$json.thread_id, $json.message_id, $json.token, $json.action, $json.anchor ?? $json.reason ?? "", $json.historyId ?? ""] }}'}),
];

const edge = name => ({node: name, type: 'main', index: 0});
const connections = Object.fromEntries([
  ['Reconcile labels once', 'Claim active threads'],
  ['Reconcile labels each minute', 'Claim active threads'],
  ['Claim active threads', 'Read current Gmail labels'],
  ['Read current Gmail labels', 'Plan label reconciliation'],
  ['Plan label reconciliation', 'Need Gmail label history'],
  ['Read label removal history', 'Compare removal with arrival order'],
  ['Compare removal with arrival order', 'Should add Needs Attention'],
  ['Add the approved Needs Attention label', 'Verify the added label'],
  ['Verify the added label', 'Record label state'],
].map(([from, to]) => [from, {main: [[edge(to)]]}]));
connections['Need Gmail label history'] = {
  main: [[edge('Read label removal history')], [edge('Should add Needs Attention')]],
};
connections['Should add Needs Attention'] = {
  main: [[edge('Add the approved Needs Attention label')], [edge('Record label state')]],
};
const settings = {
  executionOrder: 'v1', executionTimeout: 90, timezone: 'America/Chicago',
  ...rolloutErrorSettings(), saveDataSuccessExecution: 'none',
  saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({name: 'Email triage - reconcile Needs Attention Gmail label', active: false, nodes, connections, settings}, null, 2));

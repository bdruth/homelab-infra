import { rolloutErrorSettings } from './rollout-error-settings.mjs';
import {randomUUID} from 'node:crypto';

const [postgresId, pushoverId] = process.argv.slice(2);
if (!postgresId || !pushoverId) throw new Error('Pass the PostgreSQL and Pushover credential IDs.');

const node = (name, type, typeVersion, position, parameters, extra = {}) => ({
  id: randomUUID(), name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const pg = (name, position, query, options = {}) => node(name, 'postgres', 2.6, position,
  {operation: 'executeQuery', query, options},
  {credentials: {postgres: {id: postgresId, name: 'Email triage ledger'}}});
const schedule = 'Check each minute';
const claim = 'Claim one Needs Attention admission';
const send = 'Send Pushover notification';
const result = 'Record Pushover response';
const unknown = 'Record unconfirmed delivery';
const claimItem = "$('" + claim + "').item.json";
const record = (name, position, outcome) => pg(name, position,
  'SELECT email_triage.finish_alert($1, $2::uuid, $3) AS recorded',
  {queryReplacement: '={{ [' + claimItem + '.incident_key, ' + claimItem + '.dispatch_token, ' + outcome + '] }}'});

const nodes = [
  node(schedule, 'scheduleTrigger', 1.2, [0, 0],
    {rule: {interval: [{field: 'minutes', minutesInterval: 1}]}}),
  pg(claim, [230, 0], 'SELECT * FROM email_triage.claim_needs_attention_alert()'),
  node(send, 'httpRequest', 4.2, [460, 0], {
    method: 'POST', url: 'https://api.pushover.net/1/messages.json',
    authentication: 'genericCredentialType', genericAuthType: 'httpCustomAuth',
    sendBody: true, specifyBody: 'json',
    jsonBody: '={{ JSON.stringify({title: "Gmail Needs Attention",'
      + ' message: "A conversation needs your attention.", priority: 0,'
      + ' url: "https://mail.google.com/mail/#all/" + encodeURIComponent($json.thread_id),'
      + ' url_title: "Open Gmail conversation"}) }}',
    options: {redirect: {redirect: {followRedirects: false}}, timeout: 15000,
      response: {response: {fullResponse: true, neverError: true, responseFormat: 'json'}}},
  }, {
    credentials: {httpCustomAuth: {id: pushoverId, name: 'Gmail triage Pushover'}},
    onError: 'continueErrorOutput',
  }),
  record(result, [690, -100], '$json.statusCode === 200 && $json.body?.status === 1'
    + ' ? "sent" : $json.statusCode >= 400 && $json.statusCode < 500 ? "failed" : "unknown"'),
  record(unknown, [690, 100], '"unknown"'),
];
const edge = name => ({node: name, type: 'main', index: 0});
const connections = {
  [schedule]: {main: [[edge(claim)]]},
  [claim]: {main: [[edge(send)]]},
  [send]: {main: [[edge(result)], [edge(unknown)]]},
};
const settings = {
  executionOrder: 'v1', executionTimeout: 45, timezone: 'America/Chicago',
  ...rolloutErrorSettings(), saveDataSuccessExecution: 'none',
  saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({name: 'Email triage - notify on Needs Attention', nodes, connections, settings}));

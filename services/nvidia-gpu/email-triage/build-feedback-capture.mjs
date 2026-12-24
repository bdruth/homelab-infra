import { collectFeedback } from './feedback-verdicts.mjs';

const [readCredentialId, postgresId, neededLabelId, noActionLabelId] = process.argv.slice(2);
if (!readCredentialId || !postgresId || neededLabelId === noActionLabelId
    || ![neededLabelId, noActionLabelId].every(id => /^Label_\d+$/.test(id ?? ''))) {
  throw new Error('Pass the Gmail read and PostgreSQL credential IDs and two distinct feedback label IDs.');
}

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...extra,
});
const code = (id, name, position, jsCode) => node(id, name, 'code', 2, position, {
  mode: 'runOnceForAllItems', jsCode,
});
const gmail = (id, name, position, labelId) => {
  const url = 'https://gmail.googleapis.com/gmail/v1/users/me/messages'
    + '?maxResults=500&includeSpamTrash=true&fields=messages(id,threadId),nextPageToken,resultSizeEstimate'
    + '&labelIds=' + labelId;
  return node(id, name, 'httpRequest', 4.2, position, {
    method: 'GET', url, authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api',
    options: {
      redirect: { redirect: { followRedirects: false } },
      timeout: 20000,
      pagination: { pagination: {
        paginationMode: 'responseContainsNextURL',
        nextURL: '={{ ' + JSON.stringify(url + '&pageToken=') + ' + encodeURIComponent($response.body.nextPageToken) }}',
        paginationCompleteWhen: 'other',
        completeExpression: '={{ !$response.body.nextPageToken }}',
      } },
    },
  }, { credentials: { oAuth2Api: { id: readCredentialId, name: 'Gmail triage read-only' } } });
};

const manual = node('manual', 'Capture feedback once', 'manualTrigger', 1, [0, 0], {});
const schedule = node('schedule', 'Capture feedback hourly', 'scheduleTrigger', 1.2, [0, 160], {
  rule: { interval: [{ field: 'hours', hoursInterval: 1 }] },
});
const started = code('start', 'Timestamp the snapshot', [220, 0],
  'return [{json:{observed_at:new Date().toISOString()}}];');
const needed = gmail('needed', 'Read needed-action label', [440, 0], neededLabelId);
const collectNeeded = code('needed-pages', 'Collect needed-action pages', [660, 0],
  'return [{json:{pages:$input.all().map(item=>item.json)}}];');
const noAction = gmail('no-action', 'Read no-action label', [880, 0], noActionLabelId);
const normalize = code('normalize', 'Build the verdict snapshot', [1100, 0], `
${collectFeedback.toString()}
const verdicts=collectFeedback($('Collect needed-action pages').first().json.pages, $input.all().map(item=>item.json));
return [{json:{observed_at:$('Timestamp the snapshot').first().json.observed_at,verdicts}}];
`);
const save = node('save', 'Save explicit feedback metadata', 'postgres', 2.6, [1320, 0], {
  operation: 'executeQuery',
  query: `
INSERT INTO email_triage_rollout.owner_feedback_snapshot AS snapshot (observed_at, verdicts)
VALUES ($1::timestamptz, $2::jsonb)
ON CONFLICT (singleton) DO UPDATE
SET observed_at = EXCLUDED.observed_at, verdicts = EXCLUDED.verdicts
WHERE snapshot.observed_at < EXCLUDED.observed_at
RETURNING observed_at, jsonb_array_length(verdicts) AS verdict_count
`,
  options: { queryReplacement: '={{ [$json.observed_at, JSON.stringify($json.verdicts)] }}' },
}, { credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } } });
const downstream = [started, needed, collectNeeded, noAction, normalize, save];
const edges = [[manual, started], [schedule, started],
  ...downstream.slice(0, -1).map((source, index) => [source, downstream[index + 1]])];
const connections = Object.fromEntries(edges.map(([source, target]) =>
  [source.name, { main: [[{ node: target.name, type: 'main', index: 0 }]] }]));
const settings = {
  executionOrder: 'v1', executionTimeout: 180, saveDataErrorExecution: 'none',
  saveDataSuccessExecution: 'none', saveExecutionProgress: false, saveManualExecutions: false,
};
console.log(JSON.stringify({ name: 'Email triage - capture owner feedback', nodes: [manual, schedule, ...downstream],
  connections, settings }));

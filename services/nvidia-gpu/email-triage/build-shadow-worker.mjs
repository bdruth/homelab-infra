import { rolloutErrorSettings } from './rollout-error-settings.mjs';
import { fileURLToPath } from 'node:url';
import { buildSync } from 'esbuild';
import { canKeepQuietAfterFirstPass, categories, classifyResponse, classifyReviewedWindows, deadlineIsToday, instructions, prepare, shouldRetryHttp } from './classifier.mjs';
import { assessOlderStatus, findLaterThreadMessage } from './older-status.mjs';

const [gmailId, postgresId, colibriId, option] = process.argv.slice(2);
if (!gmailId || !postgresId || !colibriId || (option && !['--first-pass', '--serial-first-pass'].includes(option))) {
  throw new Error('Pass the Gmail, PostgreSQL, and model credential IDs, optionally followed by --first-pass or --serial-first-pass.');
}
const serialFirstPass = option === '--serial-first-pass';
const firstPass = option === '--first-pass' || serialFirstPass;
// Bundle the parser into this Code node so the runner needs no additional module permissions.
const normalizationCode = buildSync({
  stdin: {
    contents: "import { normalizeGmailMessage as normalize } from './gmail.mjs'; normalizeGmailMessage = normalize;",
    resolveDir: fileURLToPath(new URL('.', import.meta.url)),
  },
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: 'es2022',
  minify: true,
  legalComments: 'inline',
  write: false,
}).outputFiles[0].text;

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: `n8n-nodes-base.${type}`, typeVersion, position, parameters, ...extra,
});
const pg = (id, name, at, query, options = {}) => node(id, name, 'postgres', 2.6, at,
  { operation: 'executeQuery', query, options },
  { credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } } },
);
const code = (id, name, at, jsCode) => node(id, name, 'code', 2, at, { mode: 'runOnceForEachItem', jsCode });
const gmail = (id, name, at, url) => node(id, name, 'httpRequest', 4.2, at, {
  method: 'GET', url, authentication: 'genericCredentialType', genericAuthType: 'oAuth2Api',
  options: { redirect: { redirect: { followRedirects: false } }, timeout: 20000,
    response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } },
}, {
  credentials: { oAuth2Api: { id: gmailId, name: 'Gmail triage read-only' } },
  onError: 'continueRegularOutput',
});
const edge = name => ({ node: name, type: 'main', index: 0 });
const check = (id, name, at, expression) => node(id, name, 'if', 2.2, at, {
  conditions: {
    options: { caseSensitive: true, typeValidation: 'strict', version: 2 },
    conditions: [{ id, leftValue: expression, operator: { type: 'boolean', operation: 'true', singleValue: true } }],
    combinator: 'and',
  },
  options: {},
});
const validationCode = `
const categories = ${JSON.stringify(categories)};
${classifyResponse.toString()}
${classifyReviewedWindows.toString()}
${shouldRetryHttp.toString()}
`;
const nodes = [
  node('manual', 'Run shadow review', 'manualTrigger', 1, [0, 0], {}),
  node('schedule', 'Check pending email each minute', 'scheduleTrigger', 1.2, [0, 190],
    { rule: { interval: [{ field: 'minutes', minutesInterval: 1 }] } }),
  pg('claim', 'Claim pending email', [230, 0],
    "SELECT message_id, thread_id, claim_token, NOT is_live AS backlog, NOT is_live AND received_at < clock_timestamp() - interval '30 days' AS old_backfill FROM email_triage.claim_message("
      + (serialFirstPass ? "interval '4 minutes', true" : "interval '60 minutes'") + ")"),
  node('fetch', 'Fetch Gmail message read-only', 'httpRequest', 4.2, [460, 0], {
    url: '={{ "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + encodeURIComponent($json.message_id) }}',
    authentication: 'genericCredentialType',
    genericAuthType: 'oAuth2Api',
    sendQuery: true,
    queryParameters: { parameters: [{ name: 'format', value: 'full' }] },
    options: { redirect: { redirect: { followRedirects: false } }, timeout: 20000,
      response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } },
  }, {
    credentials: { oAuth2Api: { id: gmailId, name: 'Gmail triage read-only' } },
    onError: 'continueRegularOutput',
  }),
  code('prepare', 'Prepare current Gmail message', [690, 0], `
let normalizeGmailMessage;
${normalizationCode}
${prepare.toString()}
${shouldRetryHttp.toString()}
const claim = $('Claim pending email').item.json;
const message = $json.body;
let prepared;
if (shouldRetryHttp($json)) {
  prepared = {review: 'gmail_get_retryable'};
} else if ($json.statusCode === 404) {
  prepared = {ignore: 'gmail_message_removed'};
} else if ($json.statusCode !== 200 || message?.id !== claim.message_id || message?.threadId !== claim.thread_id) {
  prepared = {review: 'gmail_get_failed'};
} else if (message.labelIds !== undefined && !Array.isArray(message.labelIds)) {
  prepared = {review: 'gmail_labels_unavailable'};
// Gmail omits labelIds when a message has no labels, so it is not in the Inbox.
} else if (!message.labelIds?.includes('INBOX') || message.labelIds.some(label => ['SPAM', 'TRASH', 'DRAFT'].includes(label))) {
  prepared = {ignore: 'outside_inbox'};
} else {
  try {
    const email = normalizeGmailMessage(message);
    prepared = prepare(email);
    if (prepared.input) prepared.input.received_at = email.receivedAt;
  } catch {
    prepared = {review: 'gmail_format_invalid'};
  }
}
const messages = prepared.input ? [
  {role: 'system', content: ${JSON.stringify(instructions)}},
  {role: 'user', content: JSON.stringify(prepared.input)},
] : undefined;
return {json: {id: claim.message_id, threadId: claim.thread_id, token: claim.claim_token, backlog: claim.backlog, oldBackfill: claim.old_backfill, prepared, messages}};
`),
  check('prepared', 'Can review current text', [920, 0], '={{ !!$json.messages }}'),
  node('review', 'Review full text or sequential windows', 'httpRequest', 4.2, [1150, -120], {
    method: 'POST',
    url: 'http://127.0.0.1:18082/review',
    authentication: 'genericCredentialType',
    genericAuthType: 'httpHeaderAuth',
    sendBody: true,
    specifyBody: 'json',
    jsonBody: '={{ JSON.stringify({messages: $json.messages}) }}',
    options: { redirect: { redirect: { followRedirects: false } }, timeout: 3250000,
      response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } },
  }, {
    credentials: { httpHeaderAuth: { id: colibriId, name: 'Colibri email triage pilot' } },
    onError: 'continueRegularOutput',
  }),
  code('verify', 'Validate response against current text', [1380, -120], `
${validationCode}
${deadlineIsToday.toString()}
const {id, threadId, token, backlog, prepared} = $('Prepare current Gmail message').item.json;
const decision = classifyReviewedWindows($json, prepared);
const olderCandidate = backlog && (decision.route === 'queue' || decision.route === 'urgent');
const urgentDeadline = !backlog && decision.category === 'deadline' &&
  deadlineIsToday(decision.evidence, prepared.input.received_at);
return {json: {id, threadId, token, category: decision.category,
  reason: urgentDeadline ? 'deadline_imminent' : decision.reason ?? '',
  olderCandidate, evidence: olderCandidate ? decision.evidence : undefined}};
`),
  check('older', 'Check current status for older candidates', [1610, -120], '={{ $json.olderCandidate }}'),
  gmail('thread', 'Read Gmail thread metadata', [1840, -260],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/threads/" + encodeURIComponent($json.threadId) + "?format=metadata&fields=id,messages(id,threadId,internalDate,labelIds)" }}'),
  code('latest', 'Select latest later message in thread', [2070, -260], `
${findLaterThreadMessage.toString()}
${shouldRetryHttp.toString()}
const candidate = $('Validate response against current text').item.json;
const original = $('Prepare current Gmail message').item.json.prepared.input;
const later = findLaterThreadMessage($json, candidate.threadId, candidate.id, original.received_at);
const hasOriginal = $json.body?.id === candidate.threadId &&
  Array.isArray($json.body.messages) && $json.body.messages.some(message => message?.id === candidate.id);
const statusReason = shouldRetryHttp($json) ? 'gmail_get_retryable' :
  $json.statusCode !== 200 || !hasOriginal ? 'older_thread_metadata_unavailable' : '';
return {json: {laterId: later?.id, laterDate: later?.internalDate, statusReason}};
`),
  check('has-later', 'Has a later thread message', [2300, -260], '={{ !!$json.laterId }}'),
  gmail('later', 'Read latest later message', [2530, -360],
    '={{ "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + encodeURIComponent($json.laterId) + "?format=full&fields=id,threadId,internalDate,payload" }}'),
  code('status', 'Check if issue still needs attention', [2760, -260], `
let normalizeGmailMessage;
${normalizationCode}
${prepare.toString()}
${assessOlderStatus.toString()}
${shouldRetryHttp.toString()}
const selected = $('Select latest later message in thread').item.json;
const {id, token, category, evidence, threadId} = $('Validate response against current text').item.json;
const {prepared, oldBackfill} = $('Prepare current Gmail message').item.json;
let later;
let reason = selected.statusReason;
if (selected.laterId) {
  const reply = $json.body;
  if (shouldRetryHttp($json)) reason = 'gmail_get_retryable';
  else if ($json.statusCode !== 200 || reply?.id !== selected.laterId || reply?.threadId !== threadId
      || reply?.internalDate !== selected.laterDate) reason = 'older_thread_message_unavailable';
  else {
    try { later = prepare(normalizeGmailMessage(reply)).current; } catch {}
    if (!later) reason = 'older_thread_text_unavailable';
  }
}
const decision = reason ? {category: 'uncertain', reason} : assessOlderStatus(category, evidence, prepared.current, later,
  new Date().toISOString(), {receivedAt: prepared.input.received_at, recent: !oldBackfill});
return {json: {id, token, ...decision}};
`),
  code('unavailable', 'Record why classification was skipped', [1150, 100], `
const {id, token, prepared} = $json;
return {json: {id, token, category: prepared.ignore ? 'routine' : 'uncertain',
  reason: prepared.ignore ?? prepared.review}};
`),
  pg('save', 'Complete shadow review', [2990, 0],
    "SELECT email_triage.complete_review($1, $2::uuid, $3, NULLIF($4, '')) AS committed",
    { queryReplacement: '={{ [$json.id, $json.token, $json.category, $json.reason] }}' },
  ),
];

const connections = Object.fromEntries([
  ['Run shadow review', 'Claim pending email'],
  ['Check pending email each minute', 'Claim pending email'],
  ['Claim pending email', 'Fetch Gmail message read-only'],
  ['Fetch Gmail message read-only', 'Prepare current Gmail message'],
  ['Prepare current Gmail message', 'Can review current text'],
  ['Review full text or sequential windows', 'Validate response against current text'],
  ['Validate response against current text', 'Check current status for older candidates'],
  ['Read Gmail thread metadata', 'Select latest later message in thread'],
  ['Select latest later message in thread', 'Has a later thread message'],
  ['Read latest later message', 'Check if issue still needs attention'],
  ['Check if issue still needs attention', 'Complete shadow review'],
  ['Record why classification was skipped', 'Complete shadow review'],
].map(([from, to]) => [from, { main: [[edge(to)]] }]));
connections['Can review current text'] = {
  main: [[edge('Review full text or sequential windows')], [edge('Record why classification was skipped')]],
};
connections['Check current status for older candidates'] = {
  main: [[edge('Read Gmail thread metadata')], [edge('Complete shadow review')]],
};
connections['Has a later thread message'] = {
  main: [[edge('Read latest later message')], [edge('Check if issue still needs attention')]],
};

if (firstPass) {
  nodes.push(
    code('fast-size', 'Bound the optional first pass', [940, -360], `
return {json: {...$json, fastFits: Buffer.byteLength(JSON.stringify({messages: $json.messages})) <= 6500}};
`),
    check('fast-fits', 'Can use the fast model', [1170, -360], '={{ $json.fastFits }}'),
    node('first-pass', 'Ask the local first-pass model', 'httpRequest', 4.2, [1400, -360], {
      method: 'POST',
      url: serialFirstPass ? 'http://127.0.0.1:18083/first-pass' : 'http://127.0.0.1:18082/first-pass',
      authentication: 'genericCredentialType',
      genericAuthType: 'httpHeaderAuth',
      sendBody: true,
      specifyBody: 'json',
      jsonBody: '={{ JSON.stringify({messages: $json.messages}) }}',
      options: { redirect: { redirect: { followRedirects: false } }, timeout: 145000,
        response: { response: { fullResponse: true, neverError: true, responseFormat: 'json' } } },
    }, {
      credentials: { httpHeaderAuth: { id: colibriId, name: 'Colibri email triage pilot' } },
      onError: 'continueRegularOutput',
    }),
    code('fast-decision', 'Check first-pass disposition', [1630, -360], `
${validationCode}
${canKeepQuietAfterFirstPass.toString()}
const item = $('Prepare current Gmail message').item.json;
const decision = classifyReviewedWindows($json, item.prepared);
const quiet = canKeepQuietAfterFirstPass(decision, item.prepared);
return {json: quiet ? {id: item.id, token: item.token, category: 'routine', reason: '', quiet} : {...item, quiet}};
`),
    check('quiet', 'Can keep the message quiet', [1860, -360], '={{ $json.quiet }}'),
  );
  connections['Can review current text'].main[0] = [edge('Bound the optional first pass')];
  connections['Bound the optional first pass'] = {main: [[edge('Can use the fast model')]]};
  connections['Can use the fast model'] = {
    main: [[edge('Ask the local first-pass model')], [edge('Review full text or sequential windows')]],
  };
  connections['Ask the local first-pass model'] = {main: [[edge('Check first-pass disposition')]]};
  connections['Check first-pass disposition'] = {main: [[edge('Can keep the message quiet')]]};
  connections['Can keep the message quiet'] = {
    main: [[edge('Complete shadow review')], [edge('Review full text or sequential windows')]],
  };
}

const settings = {
  executionOrder: 'v1',
  executionTimeout: serialFirstPass ? 180 : 3420,
  ...rolloutErrorSettings(),
  saveDataSuccessExecution: 'none',
  saveExecutionProgress: false,
  saveManualExecutions: false,
  timezone: 'America/Chicago',
};
if (serialFirstPass) {
  const serialNodes = nodes.filter(node => [
    'manual', 'claim', 'fetch', 'prepare', 'prepared', 'fast-size', 'fast-fits', 'first-pass', 'fast-decision',
  ].includes(node.id));
  const settle = 'Record routine result or defer to Colibri';
  serialNodes.push(pg('settle', settle, [1950, 0],
    'SELECT email_triage.settle_first_pass($1, $2::uuid, $3::boolean) AS committed',
    {queryReplacement: '={{ [$json.id, $json.token, $json.quiet === true] }}'}));
  const serialConnections = Object.fromEntries([
    'Run shadow review', 'Claim pending email', 'Fetch Gmail message read-only', 'Prepare current Gmail message',
    'Bound the optional first pass', 'Ask the local first-pass model',
  ].map(name => [name, connections[name]]));
  serialConnections['Can review current text'] = {
    main: [[edge('Bound the optional first pass')], [edge(settle)]],
  };
  serialConnections['Can use the fast model'] = {
    main: [[edge('Ask the local first-pass model')], [edge(settle)]],
  };
  serialConnections['Check first-pass disposition'] = {main: [[edge(settle)]]};
  console.log(JSON.stringify({name: 'Email triage - serial backfill first pass', nodes: serialNodes,
    connections: serialConnections, settings}, null, 2));
} else {
  console.log(JSON.stringify({ name: 'Email triage - Gmail shadow worker', nodes, connections, settings }, null, 2));
}

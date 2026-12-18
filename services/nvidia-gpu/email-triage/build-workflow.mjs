import { categories, classifyResponse, instructions, prepare } from './classifier.mjs';
import { fixtures } from './fixtures.mjs';

const credentialId = process.argv[2];
if (!credentialId) throw new Error('Pass the n8n HTTP Header Auth credential ID.');

const node = (id, name, type, typeVersion, position, parameters, extra = {}) => ({
  id, name, type: `n8n-nodes-base.${type}`, typeVersion, position, parameters, ...extra,
});
const code = (id, name, position, jsCode, mode = 'runOnceForEachItem') =>
  node(id, name, 'code', 2, position, { mode, language: 'javaScript', jsCode });
const edge = name => ({ node: name, type: 'main', index: 0 });

const nodes = [
  node('manual', 'Run synthetic cases', 'manualTrigger', 1, [0, 0], {}),
  code('prepare', 'Prepare synthetic message', [240, 0], `
${prepare.toString()}
return ${JSON.stringify(fixtures)}.map(({id, expected, ...email}) => ({
  json: {id, expected, prepared: prepare(email)},
  pairedItem: {item: 0},
}));
`, 'runOnceForAllItems'),
  node('batch', 'One email at a time', 'splitInBatches', 3, [460, 0], {
    batchSize: 1,
    options: {},
  }),
  node('if', 'Plain text within budget', 'if', 2.2, [690, 150], {
    conditions: {
      options: { caseSensitive: true, typeValidation: 'strict', version: 2 },
      conditions: [{ id: 'bounded', leftValue: '={{ !$json.prepared.review }}', operator: { type: 'boolean', operation: 'true', singleValue: true } }],
      combinator: 'and',
    },
    options: {},
  }),
  code('request', 'Compose model request', [920, 50], `
return {json: {id: $json.id, expected: $json.expected, prepared: $json.prepared, payload: {
  model: 'qwen38-iq3-pilot',
  messages: [{role: 'system', content: ${JSON.stringify(instructions)}}, {role: 'user', content: JSON.stringify($json.prepared.input)}],
  stream: false, temperature: 0, enable_thinking: false, max_tokens: 160,
}}};
`),
  node('inference', 'Review with Colibri', 'httpRequest', 4.2, [1150, 50], {
    method: 'POST',
    url: 'http://127.0.0.1:18081/v1/chat/completions',
    authentication: 'genericCredentialType',
    genericAuthType: 'httpHeaderAuth',
    sendBody: true,
    specifyBody: 'json',
    jsonBody: '={{ JSON.stringify($json.payload) }}',
    options: {
      redirect: { redirect: { followRedirects: false } },
      timeout: 180000,
    },
  }, {
    credentials: { httpHeaderAuth: { id: credentialId, name: 'Colibri email triage pilot' } },
    onError: 'continueRegularOutput',
  }),
  code('verify', 'Verify model decision', [1370, 50], `
const categories = ${JSON.stringify(categories)};
${classifyResponse.toString()}
const {id, expected, prepared} = $('Compose model request').item.json;
const decision = $json.error
  ? {route: 'review', category: 'uncertain', reason: 'model_request_failed'}
  : classifyResponse($json, prepared);
return {json: {id, expected, passed: decision.category === expected, ...decision,
  ...(Number.isInteger($json.usage?.prompt_tokens) ? {promptTokens: $json.usage.prompt_tokens} : {}),
}};
`),
  code('manual-review', 'Report input for manual review', [920, 250], `
return {json: {id: $json.id, expected: $json.expected, passed: $json.expected === 'uncertain',
  route: 'review', category: 'uncertain', reason: $json.prepared.review}};
`),
  code('summary', 'Summarize synthetic run', [700, -180], `
const cases = $input.all().map(item => item.json);
return [{json: {total: cases.length, passed: cases.filter(item => item.passed).length, cases}}];
`, 'runOnceForAllItems'),
];

const connections = {
  'Run synthetic cases': { main: [[edge('Prepare synthetic message')]] },
  'Prepare synthetic message': { main: [[edge('One email at a time')]] },
  'One email at a time': { main: [[edge('Summarize synthetic run')], [edge('Plain text within budget')]] },
  'Plain text within budget': { main: [[edge('Compose model request')], [edge('Report input for manual review')]] },
  'Compose model request': { main: [[edge('Review with Colibri')]] },
  'Review with Colibri': { main: [[edge('Verify model decision')]] },
  'Verify model decision': { main: [[edge('One email at a time')]] },
  'Report input for manual review': { main: [[edge('One email at a time')]] },
};

const settings = {
  executionOrder: 'v1',
  executionTimeout: 1500,
  saveDataErrorExecution: 'none',
  saveDataSuccessExecution: 'none',
  saveExecutionProgress: false,
  saveManualExecutions: false,
  timezone: 'America/Chicago',
};

console.log(JSON.stringify({ name: 'Email triage - synthetic pilot', nodes, connections, settings }, null, 2));

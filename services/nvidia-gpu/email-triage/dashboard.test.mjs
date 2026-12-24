import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

function codeNode(filename, name, ...credentials) {
  const script = fileURLToPath(new URL(filename, import.meta.url));
  const output = execFileSync(process.execPath, [script, ...credentials], { encoding: 'utf8' });
  const workflow = JSON.parse(output);
  const node = workflow.nodes.find(candidate => candidate.name === name);
  return new Function('$input', node.parameters.jsCode);
}

test('dashboard places processing failures outside the mail review queue', () => {
  const render = codeNode('build-dashboard.mjs', 'Render dashboard', 'test-ledger', 'test-login');
  const received_at = '2026-12-24T02:00:00Z';
  const json = {
    snapshot: '2026-12-24T02:05:00Z',
    health: { live_pending: 0, last_live_checkpoint: received_at },
    attention: [{ thread_id: 'attention-thread', category: 'personal_reply', received_at }],
    exceptions: [
      { thread_id: 'failed-thread', failed: true, review_reason: 'missing_plain_text', received_at },
      { thread_id: 'uncertain-thread', failed: false, review_reason: 'model_uncertain', received_at },
    ],
    workflow_failures: 3,
  };
  const [{ json: { html } }] = render({ first: () => ({ json }) });
  const pipeline = html.indexOf('id="pipeline-heading"');
  assert.ok(pipeline > 0);
  const reviews = html.slice(0, pipeline);
  assert.match(reviews, /Needs Attention · 1/);
  assert.match(reviews, /Separate review · 1/);
  assert.match(reviews, /attention-thread/);
  assert.match(reviews, /uncertain-thread/);
  assert.doesNotMatch(reviews, /failed-thread/);
  assert.match(html.slice(pipeline), /Processing failures · 1/);
  assert.match(html.slice(pipeline), /failed-thread/);
  assert.match(html.slice(pipeline), /3 recorded workflow failures in 24h/);

  json.workflow_failures = null;
  const [unconfigured] = render({ first: () => ({ json }) });
  assert.match(unconfigured.json.html, /Workflow failure tracking unavailable/);
  assert.doesNotMatch(unconfigured.json.html, /0 recorded workflow failures/);
});

test('error workflow forwards two identifiers and discards all payload fields', () => {
  const select = codeNode('build-rollout-errors.mjs', 'Select failure metadata', 'test-ledger');
  const input = json => ({ first: () => ({ json }) });
  assert.deepEqual(select(input({
    workflow: { id: 'triage-rollout-live', name: 'Live intake' },
    execution: { id: 123, error: { message: 'synthetic exception', stack: 'synthetic stack' } },
    message: 'synthetic mail body',
  })), [{ json: { workflowId: 'triage-rollout-live', executionId: '123' } }]);
  assert.deepEqual(select(input({
    workflow: { id: 'triage-rollout-live' }, trigger: { error: { message: 'trigger failed' } },
  })), [{ json: { workflowId: 'triage-rollout-live', executionId: '' } }]);
  assert.deepEqual(select(input({
    workflow: { id: 'unrelated-workflow' }, execution: { id: '456' },
  })), []);
});

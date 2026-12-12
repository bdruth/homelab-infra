import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

// Run the generated staging node the way n8n does, with its inputs stubbed.
const cwd = fileURLToPath(new URL('.', import.meta.url));
const workflow = JSON.parse(execFileSync(process.execPath, ['build-intake.mjs', 'live', 'gmail', 'ledger'],
  { cwd, encoding: 'utf8' }));
const code = workflow.nodes.find(node => node.name === 'Stage metadata for atomic enqueue').parameters.jsCode;
const run = new Function('$', '$input', code);

const stage = replies => {
  const plan = { kind: 'history', stream: 'live', expected: '{}', activationMs: 0, requestedAt: 1, cursor: { historyId: '1' } };
  const page = { statusCode: 200, body: { historyId: '2', history: [{ id: '2',
    messagesAdded: replies.map(reply => ({ message: { id: reply.id } })) }] } };
  const nodes = { 'Plan Gmail request': plan, 'Fetch Gmail page': page };
  const $ = name => ({ first: () => ({ json: nodes[name] }) });
  const items = replies.map(({ id, labelIds }) => ({ json: { statusCode: 200,
    body: { id, threadId: 'thread-' + id, internalDate: '1790000000000', labelIds } } }));
  return run($, { all: () => items })[0].json.messages.map(message => message.message_id);
};

test('a message with no labels is skipped instead of stopping intake', () => {
  // Gmail omits labelIds entirely when a message has none.
  assert.deepEqual(stage([{ id: 'archived', labelIds: undefined }, { id: 'inbox', labelIds: ['INBOX'] }]), ['inbox']);
});

test('only Inbox messages are queued, and malformed labels still stop intake', () => {
  assert.deepEqual(stage([{ id: 'a', labelIds: [] }, { id: 'b', labelIds: ['INBOX', 'SPAM'] }]), []);
  assert.throws(() => stage([{ id: 'a', labelIds: 'INBOX' }]), /metadata incomplete/);
});

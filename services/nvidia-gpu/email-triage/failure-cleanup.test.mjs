import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const cwd = fileURLToPath(new URL('.', import.meta.url));
const workflow = JSON.parse(execFileSync(process.execPath, ['build-failure-cleanup.mjs', 'gmail', 'ledger'],
  { cwd, encoding: 'utf8' }));
const code = name => workflow.nodes.find(node => node.name === name).parameters.jsCode;

// Run the selection node for one response per failure, as n8n does.
const select = responses => {
  const failures = responses.map((_, index) => ({ json: { message_id: `m${index}` } }));
  const input = { all: () => responses.map(json => ({ json })) };
  return new Function('$', '$input', code('Select messages that left the Inbox'))(
    () => ({ all: () => failures }), input).map(item => item.json);
};
const found = (index, labelIds) => ({ statusCode: 200, body: { id: `m${index}`, labelIds } });

test('only messages that left the Inbox are closed', () => {
  assert.deepEqual(select([
    found(0, ['INBOX']),
    found(1, undefined),
    found(2, ['UNREAD']),
    found(3, ['INBOX', 'TRASH']),
    { statusCode: 404 },
  ]), [
    { id: 'm1', outcome: 'outside_inbox' },
    { id: 'm2', outcome: 'outside_inbox' },
    { id: 'm3', outcome: 'outside_inbox' },
    { id: 'm4', outcome: 'gmail_message_removed' },
  ]);
});

test('an unreadable or mismatched response leaves the failure in place', () => {
  assert.deepEqual(select([
    { statusCode: 500 },
    { statusCode: 401, body: {} },
    { error: { message: 'timeout' } },
    { statusCode: 200, body: { id: 'another-message' } },
    found(4, 'INBOX'),
  ]), []);
});

test('an empty ledger result reads nothing from Gmail', () => {
  const rows = new Function('$input', code('Keep failure rows'));
  assert.deepEqual(rows({ all: () => [{ json: { success: true } }] }), []);
});

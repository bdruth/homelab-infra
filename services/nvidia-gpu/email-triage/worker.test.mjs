import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

// Run the generated Prepare node the way n8n does, with its two inputs stubbed.
const cwd = fileURLToPath(new URL('.', import.meta.url));
const workflow = JSON.parse(execFileSync(process.execPath, ['build-shadow-worker.mjs', 'gmail', 'ledger', 'colibri'],
  { cwd, encoding: 'utf8', maxBuffer: 1 << 24 }));
const code = [workflow].flat()[0].nodes.find(node => node.name === 'Prepare current Gmail message').parameters.jsCode;
const run = new Function('$', '$json', code);

const prepared = labelIds => {
  const claim = { message_id: 'message', thread_id: 'thread' };
  const body = { id: 'message', threadId: 'thread', internalDate: '1790000000000', labelIds,
    payload: { mimeType: 'text/plain', body: { data: Buffer.from('Your parcel was delivered.').toString('base64url') } } };
  return run(() => ({ item: { json: claim } }), { statusCode: 200, body }).json.prepared;
};

test('a message with no labels at all is outside the Inbox', () => {
  // Gmail omits labelIds entirely when a message has none.
  assert.deepEqual(prepared(undefined), { ignore: 'outside_inbox' });
});

test('only an Inbox message is prepared for review', () => {
  assert.equal(prepared(['INBOX']).current, 'Your parcel was delivered.');
  for (const labelIds of [[], ['UNREAD'], ['INBOX', 'TRASH']]) {
    assert.deepEqual(prepared(labelIds), { ignore: 'outside_inbox' });
  }
  assert.deepEqual(prepared('INBOX'), { review: 'gmail_labels_unavailable' });
});

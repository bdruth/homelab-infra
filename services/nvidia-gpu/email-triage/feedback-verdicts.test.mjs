import assert from 'node:assert/strict';
import test from 'node:test';
import { collectFeedback } from './feedback-verdicts.mjs';

const message = (id, threadId) => ({ id, threadId });

test('collects all pages and preserves explicit conflicts per message', () => {
  assert.deepEqual(collectFeedback(
    [{ nextPageToken: 'next', messages: [message('a', 'thread-1')] },
      { messages: [message('b', 'thread-2'), message('a', 'thread-1')] }],
    [{ messages: [message('a', 'thread-1'), message('c', 'thread-1')] }],
  ), [
    { message_id: 'a', thread_id: 'thread-1', verdict: 'conflict' },
    { message_id: 'b', thread_id: 'thread-2', verdict: 'needed_action' },
    { message_id: 'c', thread_id: 'thread-1', verdict: 'no_action_needed' },
  ]);
});

test('recognizes empty feedback and rejects incomplete or inconsistent snapshots', () => {
  const empty = [{ resultSizeEstimate: 0 }];
  assert.deepEqual(collectFeedback(empty, empty), []);
  assert.throws(() => collectFeedback([{ nextPageToken: 'missing-page', messages: [] }], empty),
    /Incomplete Gmail feedback label results/);
  assert.throws(() => collectFeedback([{}], empty), /Unexpected Gmail feedback results/);
  assert.throws(() => collectFeedback([{ messages: [message('x', 'thread-1')] }],
    [{ messages: [message('x', 'thread-2')] }]), /Inconsistent Gmail thread identifiers/);
});

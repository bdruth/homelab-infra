import assert from 'node:assert/strict';
import test from 'node:test';
import { planLabelSync, reconcileLabelRemoval } from './label-sync.mjs';

const labelId = 'Label_123';
const thread = {thread_id: 'thread', message_id: 'message'};
const observation = (...messages) => ({statusCode: 200, body: {id: 'thread', historyId: '90071992547409945', messages}});

test('failed Gmail reads keep confirmed threads queued and record only bounded reasons', () => {
  const confirmed = {...thread, label_anchor_id: 'message', label_history_id: '100'};
  const labelled = observation({id: 'message', labelIds: [labelId]});
  for (const [response, reason] of [
    [undefined, 'gmail_thread_no_status'],
    [{error: 'private'}, 'gmail_thread_no_status'],
    [{statusCode: '404 private'}, 'gmail_thread_no_status'],
    [{statusCode: 600}, 'gmail_thread_no_status'],
    [{statusCode: 404, body: {error: 'private'}}, 'gmail_thread_http_404'],
    [{...labelled, statusCode: 429}, 'gmail_thread_http_429'],
    [{statusCode: 503}, 'gmail_thread_http_503'],
    [{statusCode: 200, body: null}, 'gmail_thread_metadata_invalid'],
    [{statusCode: 200, body: {id: thread.thread_id}}, 'gmail_thread_metadata_invalid'],
    [{...labelled, body: {...labelled.body, id: 'other'}}, 'gmail_thread_id_mismatch'],
  ]) {
    assert.deepEqual(planLabelSync(confirmed, response, labelId), {action: 'error', reason});
    assert.match(reason, /^[A-Za-z0-9_-]{1,100}$/);
  }
});

test('label synchronization reuses a successful write after an ambiguous response', () => {
  assert.deepEqual(planLabelSync(thread, observation({id: 'message'}), labelId), {action: 'apply'});
  assert.deepEqual(planLabelSync(thread, observation({id: 'message', labelIds: [labelId]}), labelId),
    {action: 'confirm', anchor: 'message', historyId: '90071992547409945'});
  assert.equal(planLabelSync(thread, {statusCode: 429}, labelId).action, 'error');
});

test('a removed label requires Gmail history before dismissal or reapplication', () => {
  const applied = {...thread, label_history_id: '90071992547409939', label_anchor_id: 'message'};
  assert.deepEqual(planLabelSync(applied, observation({id: 'message'}), labelId),
    {action: 'history', historyId: '90071992547409945'});
  assert.equal(planLabelSync({...applied, label_anchor_id:'gone'}, observation({id: 'message'}), labelId).reason,
    'gmail_label_anchor_unavailable');
  assert.deepEqual(planLabelSync({...applied, message_id: 'another'}, observation({id: 'message'}, {id: 'another'}), labelId),
    {action: 'history', historyId: '90071992547409945'});
});

test('an unchanged label refreshes its removal baseline, while an absent label uses the thread observation bound', () => {
  const applied = {...thread, label_anchor_id: 'message', label_history_id: '90071992547409939'};
  const present = observation({id: 'message', labelIds: [labelId]});
  const mailbox_history_id = '90071992547409961';
  assert.deepEqual(planLabelSync({...applied, mailbox_history_id}, present, labelId),
    {action: 'confirm', anchor: 'message', historyId: mailbox_history_id});
  assert.deepEqual(planLabelSync({...applied, mailbox_history_id: '90071992547409941'}, present, labelId),
    {action: 'confirm', anchor: 'message', historyId: '90071992547409945'});
  assert.deepEqual(planLabelSync({...applied, mailbox_history_id}, observation({id: 'message'}), labelId),
    {action: 'history', historyId: '90071992547409945'});
});

test('Gmail removal order distinguishes replies before and after the dismissal', () => {
  const removal = (id, threadId, label) => ({id,
    labelsRemoved: [{message: {id: 'other-message', threadId}, labelIds: [label]}]});
  const observed = '90071992547409945';
  const response = {statusCode: 200, body: {historyId: '90071992547409949', history: [
    removal('90071992547409941', 'another-thread', labelId),
    removal('90071992547409942', 'thread', labelId),
    removal('90071992547409944', 'thread', 'Label_456'),
    removal('90071992547409947', 'thread', labelId),
  ]}};
  const reconcile = (arrival, history = response) =>
    reconcileLabelRemoval({...thread, label_anchor_id: 'message', arrival_history_id: arrival}, observed, history, labelId);
  assert.deepEqual(reconcile('90071992547409941'), {action:'dismiss', historyId:'90071992547409942'});
  assert.deepEqual(reconcile('90071992547409943'), {action:'apply'});
  assert.equal(reconcile('90071992547409943', {statusCode: 404}).reason, 'gmail_label_history_expired');
  assert.equal(reconcile('90071992547409943', {statusCode: 200, body: {...response.body,
    history: response.body.history.slice(0, 2), nextPageToken: 'more'}}).reason, 'gmail_label_history_incomplete');
});

test('a confirmed dismissal starts a fresh removal check for a provably newer reply', () => {
  const reopened = {...thread, label_anchor_id: 'old-message', label_history_id: '101',
    dismissed_history_id: '110', arrival_history_id: '150'};
  const current = observation({id: 'message'});
  current.body.historyId = '155';
  const plan = planLabelSync(reopened, current, labelId);
  assert.deepEqual(plan, {action: 'history', historyId: '155', reopenedFrom: '150'});
  for (const arrival_history_id of [null, '109', '110', '156']) {
    assert.equal(planLabelSync({...reopened, arrival_history_id}, current, labelId).reason, 'gmail_reopen_order_unverified');
  }
  const laterRemoval = {id: '154', labelsRemoved: [{message: {id: 'message', threadId: 'thread'}, labelIds: [labelId]}]};
  const review = payload => reconcileLabelRemoval(reopened, plan.historyId, payload, labelId, plan.reopenedFrom);
  assert.deepEqual(review({statusCode: 200, body: {historyId: '155'}}), {action: 'apply'});
  assert.deepEqual(review({statusCode: 200, body: {historyId: '155', history: [laterRemoval]}}),
    {action: 'dismiss', historyId: '154'});
  assert.equal(review({statusCode: 200, body: {historyId: '154'}}).reason, 'gmail_label_history_incomplete');
  assert.equal(review({statusCode: 404}).reason, 'gmail_label_history_expired');
});

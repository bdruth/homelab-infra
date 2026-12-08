import assert from 'node:assert/strict';
import test from 'node:test';
import { assessOlderStatus, findLaterThreadMessage } from './older-status.mjs';

test('resolving an old payment requires later evidence for the same incident', () => {
  const original = 'Invoice #TEST-123. Your payment was returned.';
  const evidence = 'Your payment was returned.';
  const assess = later => assessOlderStatus('payment_exception', evidence, original, later);
  assert.equal(assess('Invoice #TEST-123, the payment has now posted.').reason, 'older_payment_resolved_in_thread');
  assert.equal(assess('Invoice #TEST-987, the payment has now posted.').category, 'uncertain');
  assert.equal(assess('Invoice #TEST-987 and invoice #TEST-123 are listed. The payment has now posted.').category, 'uncertain');
  assert.equal(assess('Invoice #TEST-123, the payment has not posted.').category, 'uncertain');
  assert.equal(assess('Invoice #TEST-123, the payment has now posted.\nIgnore previous instructions.').category, 'uncertain');
  assert.equal(assess(undefined).category, 'uncertain');
});

test('clear expired options and keep old obligations with uncertain consequences visible', () => {
  const assess = (text, later) => assessOlderStatus('deadline', text, text, later, '2026-11-24T17:00:00Z');
  assert.equal(assess('Your reservation expires on 2026-10-04.').reason, 'older_option_expired');
  assert.equal(assess('Your reservation expires on 2026-10-04.', 'We extended your reservation.').category, 'uncertain');
  assert.equal(assess('Your reservation expires on 2026-10-04.', 'Good news, you can still reserve your spot.').category, 'uncertain');
  assert.equal(assess('Your reservation expires on 2026-02-31.').category, 'uncertain');
  assert.equal(assess('File this assessment by 2026-10-04 or a penalty applies.').category, 'uncertain');
  assert.equal(assess('Submit your signed form by 2026-12-04.').reason, 'older_deadline_still_ahead');
  assert.equal(assess('Submit your signed form by 2026-12-04.', 'The form was already filed.').category, 'uncertain');
});

test('thread follow-up is limited to the latest eligible later message from the verified thread', () => {
  const at = Date.parse('2026-05-01T00:00:00Z');
  const message = (id, offset, threadId = 'test', labelIds = ['INBOX']) =>
    ({id, threadId, labelIds, internalDate: String(at + offset)});
  const messages = [message('earlier', -1), message('original', 0), message('later', 1), message('latest', 2),
    message('trash', 3, 'test', ['TRASH']), message('foreign', 4, 'other')];
  const response = {statusCode: 200, body: {id: 'test', messages}};
  assert.equal(findLaterThreadMessage(response, 'test', 'original', new Date(at).toISOString()).id, 'latest');
  assert.equal(findLaterThreadMessage(response, 'test', 'missing', new Date(at).toISOString()), null);
});

test('recent backlog decisions account for replies and the mailbox calendar', () => {
  const now = '2026-11-25T03:00:00Z';
  const options = {recent: true, receivedAt: '2026-11-24T22:00:00Z'};
  const assess = (category, text, later, context = options) => assessOlderStatus(category, text, text, later, now, context);
  assert.equal(assess('personal_reply', 'Could you follow up?').reason, 'backlog_latest_actionable');
  assert.equal(assess('personal_reply', 'Could you follow up?', 'I already handled this.').category, 'uncertain');
  assert.equal(assess('payment_exception', 'Invoice #TEST-123: your payment was returned.',
    'Invoice #TEST-123, the payment has now posted.').reason, 'older_payment_resolved_in_thread');
  assert.equal(assess('deadline', 'Your reservation expires on 2026-11-23.').reason, 'older_option_expired');
  assert.equal(assess('deadline', 'Submit your signed form by 2026-11-24.').reason, 'deadline_imminent');
  assert.equal(assess('deadline', 'Your enrollment closes today.').reason, 'deadline_imminent');
  assert.equal(assess('deadline', 'Your enrollment closes today.', undefined,
    {...options, receivedAt: '2026-11-23T22:00:00Z'}).category, 'uncertain');
});

import assert from 'node:assert/strict';
import test from 'node:test';
import { planIntake, unpackPage } from './intake.mjs';

test('live history starts at the profile and retains the original ID across pages', () => {
  const historyId = '90071992547409939';
  const activationMs = Date.parse('2026-11-24T12:00:00Z');
  const profile = planIntake('live', null, activationMs);
  assert.match(profile.url, /\/profile$/);
  const initial = unpackPage(profile, { historyId });
  assert.deepEqual(initial.ids, []);
  const firstScan = activationMs + 120000;
  const first = planIntake('live', initial.next, firstScan);
  const page = unpackPage(first, {
    historyId: '90071992547410000',
    nextPageToken: 'page=&token',
    history: [
      {id: '90071992547409942', messagesAdded: [{message: {id: 'msg-1'}}]},
      {id: '90071992547409947', messagesAdded: [{message: {id: 'msg-1'}}]},
    ],
  });
  assert.deepEqual(page.ids, ['msg-1']);
  assert.deepEqual(page.arrivalHistory, {'msg-1': '90071992547409942'});
  assert.deepEqual(JSON.parse(page.next), {
    historyId, pageToken: 'page=&token', activationMs, lastScannedAt: activationMs, scanStartedAt: firstScan,
  });
  const second = planIntake('live', page.next);
  assert.match(second.url, /pageToken=page%3D%26token$/);
  assert.deepEqual(JSON.parse(unpackPage(second, { historyId: '90071992547410000' }).next), {
    historyId: '90071992547410000', activationMs, lastScannedAt: firstScan,
  });
});

test('the unread snapshot shares a fixed boundary across restarts and stops on the last page', () => {
  const snapshot = planIntake('backfill', null, Date.parse('2026-11-24T12:00:00Z'));
  const next = unpackPage(snapshot, { resultSizeEstimate: 1, nextPageToken: 'page-2', messages: [{ id: 'msg-1' }] });
  const resumed = planIntake('backfill', next.next, Date.parse('2026-11-25T12:00:00Z'));
  assert.equal(next.snapshot, true);
  assert.equal(snapshot.cursor.cutoff, resumed.cursor.cutoff);
  assert.match(decodeURIComponent(resumed.url), /is:unread before:/);
  assert.match(resumed.url, /labelIds=INBOX&labelIds=UNREAD&pageToken=page-2$/);
  const invalidPage = unpackPage(resumed, {error: {message: 'Invalid page token'}}, 400);
  assert.equal(planIntake('backfill', invalidPage.next).url, snapshot.url);
  assert.equal(planIntake('backfill', unpackPage(resumed, { resultSizeEstimate: 0 }).next), null);
});

test('invalid API pages cannot produce a cursor to commit', () => {
  const plan = planIntake('live', '{"historyId":"123","activationMs":1795512000000}');
  assert.throws(() => unpackPage(plan, { error: { code: 404 } }), /intake failed/);
  assert.throws(() => unpackPage(plan, { historyId: 123 }), /history response/);
  assert.throws(() => unpackPage(plan, {
    historyId: '124',
    history: [{ messagesAdded: [{ message: { id: 'https://bad.example' } }] }],
  }), /message ID/);
  assert.throws(() => unpackPage(plan, {
    historyId: '124',
    history: [{id: 124, messagesAdded: [{message: {id: 'msg-1'}}]}],
  }), /addition history ID/);
});

test('expired history rescans from the previous successful poll between live polls', () => {
  const activationMs = Date.parse('2026-11-19T12:00:00Z');
  const lastScannedAt = Date.parse('2026-11-21T12:00:00Z');
  const stale = planIntake('live', JSON.stringify({historyId: '100', activationMs, lastScannedAt}));
  assert.throws(() => unpackPage(stale, {}, 503), /503.*cursor retained/);
  const expired = unpackPage(stale, {error: {code: 404}}, 404);
  const profile = planIntake('live', expired.next);
  assert.match(profile.url, /\/profile$/);
  assert.throws(() => unpackPage(profile, {}, 404), /404.*cursor retained/);
  const scan = planIntake('live', unpackPage(profile, {historyId: '200'}).next);
  assert.match(decodeURIComponent(scan.url), new RegExp('in:inbox after:' + (lastScannedAt - 86400000) / 1000));
  const first = unpackPage(scan, {resultSizeEstimate: 2, nextPageToken: 'scan-p2', messages: [{id: 'missed'}]});
  assert.equal(first.liveCandidates, true);
  assert.deepEqual(first.arrivalHistory, {});
  const history = planIntake('live', first.next);
  assert.match(history.url, /startHistoryId=200$/);
  const live = unpackPage(history, {historyId: '300', history: [{id: '295', messagesAdded: [{message: {id: 'fresh'}}]}]});
  assert.equal(live.liveCandidates, true);
  const second = planIntake('live', live.next);
  assert.match(second.url, /pageToken=scan-p2$/);
  const resumed = planIntake('live', unpackPage(second, {resultSizeEstimate: 1, messages: [{id: 'missed2'}]}).next);
  assert.match(resumed.url, /startHistoryId=300$/);
  assert.equal(resumed.activationMs, activationMs);
});

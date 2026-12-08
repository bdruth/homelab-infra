export function planIntake(stream, expected, now = Date.now()) {
  const root = 'https://gmail.googleapis.com/gmail/v1/users/me';
  const cursor = expected === null ? null : JSON.parse(expected);
  const param = value => encodeURIComponent(value);
  if (stream === 'live') {
    if (cursor === null || cursor.recoverProfile === true) {
      return { stream, expected, cursor, kind: 'profile', activationMs: cursor?.activationMs ?? now,
        url: root + '/profile' };
    }
    if (!/^\d+$/.test(cursor.historyId) || !Number.isSafeInteger(cursor.activationMs)) {
      throw new Error('Invalid Gmail history checkpoint.');
    }
    if (cursor.recovery?.scanNext) {
      const { cutoff, pageToken } = cursor.recovery;
      if (!Number.isSafeInteger(cutoff)) throw new Error('Invalid Gmail recovery checkpoint.');
      const page = pageToken ? '&pageToken=' + param(pageToken) : '';
      return { stream, expected, cursor, kind: 'recovery', activationMs: cursor.activationMs,
        url: root + '/messages?maxResults=20&q=' + param('in:inbox after:' + cutoff) + page };
    }
    const page = cursor.pageToken ? '&pageToken=' + param(cursor.pageToken) : '';
    return { stream, expected, cursor, kind: 'history', activationMs: cursor.activationMs, requestedAt: now,
      url: root + '/history?maxResults=25&labelId=INBOX&historyTypes=messageAdded&startHistoryId='
      + param(cursor.historyId) + page };
  }
  if (stream !== 'backfill') throw new Error('Unknown Gmail stream.');
  const state = cursor ?? { phase: 'snapshot', cutoff: Math.floor(now / 1000) + 1 };
  if (state.phase === 'done') return null;
  if (!Number.isSafeInteger(state.cutoff) || !['snapshot', 'recent', 'older'].includes(state.phase)) {
    throw new Error('Invalid Gmail backfill checkpoint.');
  }
  const snapshot = state.phase === 'snapshot';
  const query = state.phase === 'recent' ? 'in:inbox after:' + state.cutoff
    : 'in:inbox is:unread before:' + state.cutoff;
  const page = state.pageToken ? '&pageToken=' + param(state.pageToken) : '';
  return { stream, expected, cursor: state, kind: 'backfill',
    url: root + '/messages?maxResults=' + (snapshot ? 100 : 20) + '&q=' + param(query)
      + (snapshot ? '&labelIds=INBOX&labelIds=UNREAD' : '') + page };
}

export function unpackPage(plan, response, status = 200) {
  const arrivalHistory = new Map();
  const result = (next, ids = []) => ({stream: plan.stream, expected: plan.expected, snapshot: plan.cursor?.phase === 'snapshot',
    next: JSON.stringify(next), activationMs: plan.activationMs,
    liveCandidates: ['history', 'recovery'].includes(plan.kind) && status === 200, ids,
    arrivalHistory: Object.fromEntries(arrivalHistory)});
  if (plan.kind === 'history' && status === 404) {
    const lastScannedAt = plan.cursor.lastScannedAt ?? plan.activationMs;
    const cutoff = Math.floor(Math.max(plan.activationMs - 1000, lastScannedAt - 86400000) / 1000);
    return result({recoverProfile: true, activationMs: plan.activationMs,
      cutoff: plan.cursor.recovery?.cutoff ?? cutoff, lastScannedAt});
  }
  if (plan.kind === 'backfill' && plan.cursor.phase === 'snapshot' && plan.cursor.pageToken
      && status === 400 && /\bpage[ _-]?token\b/i.test(response?.error?.message ?? '')) {
    return result({phase: 'snapshot', cutoff: plan.cursor.cutoff});
  }
  if (status !== 200) throw new Error('Gmail intake failed (HTTP ' + status + '); cursor retained.');
  if (!response || typeof response !== 'object' || response.error) throw new Error('Gmail intake failed.');
  if (response.nextPageToken !== undefined
      && (typeof response.nextPageToken !== 'string' || !response.nextPageToken)) {
    throw new Error('Invalid Gmail page token.');
  }
  let next;
  let candidates;
  if (plan.kind === 'profile' || plan.kind === 'history') {
    if (typeof response.historyId !== 'string' || !/^\d+$/.test(response.historyId)
        || (response.history !== undefined && !Array.isArray(response.history))) {
      throw new Error('Invalid Gmail history response.');
    }
    if (plan.kind === 'profile') {
      if (response.nextPageToken || response.history) throw new Error('Invalid Gmail profile response.');
      next = {historyId: response.historyId, activationMs: plan.activationMs};
      next.lastScannedAt = plan.cursor?.lastScannedAt ?? plan.activationMs;
      if (plan.cursor?.recoverProfile) next.recovery = {cutoff: plan.cursor.cutoff, scanNext: true};
      return result(next);
    }
    next = response.nextPageToken
      ? { historyId: plan.cursor.historyId, pageToken: response.nextPageToken, activationMs: plan.activationMs,
        lastScannedAt: plan.cursor.lastScannedAt ?? plan.activationMs,
        scanStartedAt: plan.cursor.scanStartedAt ?? plan.requestedAt }
      : { historyId: response.historyId, activationMs: plan.activationMs,
        lastScannedAt: plan.cursor.scanStartedAt ?? plan.requestedAt };
    if (plan.cursor.recovery) next.recovery = {...plan.cursor.recovery, scanNext: true};
    candidates = [];
    for (const history of response.history ?? []) {
      if (!Array.isArray(history?.messagesAdded ?? [])) throw new Error('Invalid Gmail additions in history.');
      for (const item of history?.messagesAdded ?? []) {
        const id = item?.message?.id;
        if (typeof id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(id)) throw new Error('Invalid message ID in Gmail page.');
        if (typeof history.id !== 'string' || !/^\d{1,30}$/.test(history.id)) {
          throw new Error('Invalid Gmail addition history ID.');
        }
        candidates.push(id);
        if (!arrivalHistory.has(id)) arrivalHistory.set(id, history.id);
      }
    }
  } else {
    if (!Number.isInteger(response.resultSizeEstimate)
        || (response.messages !== undefined && !Array.isArray(response.messages))) {
      throw new Error('Invalid Gmail message listing.');
    }
    if (plan.kind === 'recovery') {
      const {recovery, ...history} = plan.cursor;
      next = response.nextPageToken ? {...history,
        recovery: {...recovery, pageToken: response.nextPageToken, scanNext: false}} : history;
    } else {
      const {phase, cutoff} = plan.cursor;
      next = response.nextPageToken ? { phase, cutoff, pageToken: response.nextPageToken }
        : { phase: phase === 'recent' ? 'older' : 'done', cutoff };
    }
    candidates = (response.messages ?? []).map(message => message.id);
  }
  if (candidates.some(id => typeof id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(id))) {
    throw new Error('Invalid message ID in Gmail page.');
  }
  return result(next, [...new Set(candidates)]);
}

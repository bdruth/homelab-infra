export function planLabelSync(thread, response, labelId) {
  // Persist only the status code. Gmail errors can contain mailbox data.
  const status = response?.statusCode;
  if (!Number.isInteger(status) || status < 100 || status > 599) {
    return { action: 'error', reason: 'gmail_thread_no_status' };
  }
  if (status !== 200) {
    return { action: 'error', reason: `gmail_thread_http_${status}` };
  }
  if (typeof response.body?.id !== 'string' || !Array.isArray(response.body.messages)) {
    return { action: 'error', reason: 'gmail_thread_metadata_invalid' };
  }
  if (response.body.id !== thread.thread_id) {
    return { action: 'error', reason: 'gmail_thread_id_mismatch' };
  }
  const messages = response.body.messages;
  if (messages.length === 0 || messages.some(message =>
    typeof message?.id !== 'string' || (message.labelIds !== undefined && !Array.isArray(message.labelIds)))) {
    return { action: 'error', reason: 'gmail_thread_metadata_invalid' };
  }
  const historyId = response.body.historyId;
  const isHistoryId = id => typeof id === 'string' && /^\d{1,30}$/.test(id);
  if (!isHistoryId(historyId)) {
    return { action: 'error', reason: 'gmail_thread_history_invalid' };
  }
  const labelled = messages.find(message => message.labelIds?.includes(labelId));
  if (labelled) {
    // The intake checkpoint was read before checking that the thread is still labelled.
    const mailboxHistoryId = thread.mailbox_history_id;
    const startHistoryId = isHistoryId(mailboxHistoryId)
      && BigInt(mailboxHistoryId) > BigInt(historyId) ? mailboxHistoryId : historyId;
    return { action: 'confirm', anchor: labelled.id, historyId: startHistoryId };
  }

  if (!messages.some(message => message.id === thread.message_id)) {
    return { action: 'error', reason: 'gmail_queued_message_unavailable' };
  }
  const {dismissed_history_id: dismissal, label_history_id: baseline, arrival_history_id: arrival} = thread;
  if (isHistoryId(dismissal) && isHistoryId(baseline) && BigInt(baseline) <= BigInt(dismissal)) {
    if (!isHistoryId(arrival) || BigInt(arrival) <= BigInt(dismissal) || BigInt(arrival) > BigInt(historyId)) {
      return { action: 'error', reason: 'gmail_reopen_order_unverified' };
    }
    // The prior label cycle ended at the confirmed dismissal. Check for removals since the new arrival.
    return { action: 'history', historyId, reopenedFrom: arrival };
  }
  if (thread.label_anchor_id) {
    if (!thread.label_history_id || !messages.some(message => message.id === thread.label_anchor_id)) {
      return { action: 'error', reason: 'gmail_label_anchor_unavailable' };
    }
    return { action: 'history', historyId };
  }
  return { action: 'apply' };
}

export function reconcileLabelRemoval(thread, observedHistoryId, response, labelId, reopenedFrom) {
  if (response?.statusCode === 404) return { action: 'error', reason: 'gmail_label_history_expired' };
  if (response?.statusCode !== 200) return { action: 'error', reason: 'gmail_label_history_unavailable' };
  const {history = [], nextPageToken, historyId} = response.body ?? {};
  const isHistoryId = id => typeof id === 'string' && /^\d{1,30}$/.test(id);
  if (!Array.isArray(history) || !isHistoryId(historyId) || !isHistoryId(observedHistoryId)
      || history.some(record => !isHistoryId(record?.id) || !Array.isArray(record.labelsRemoved ?? []))) {
    return { action: 'error', reason: 'gmail_label_history_invalid' };
  }
  const observed = BigInt(observedHistoryId);
  const coveredThrough = nextPageToken ? history.at(-1)?.id : historyId;
  if (!coveredThrough || BigInt(coveredThrough) < observed) {
    return { action: 'error', reason: 'gmail_label_history_incomplete' };
  }

  const removal = history.findLast(record => BigInt(record.id) <= observed
    && (!reopenedFrom || BigInt(record.id) > BigInt(reopenedFrom))
    && (record.labelsRemoved ?? []).some(event => Array.isArray(event?.labelIds) && event.labelIds.includes(labelId)
      && (event.message?.threadId === thread.thread_id || event.message?.id === thread.label_anchor_id)));
  if (!removal) return reopenedFrom ? { action: 'apply' }
    : { action: 'error', reason: 'gmail_label_removal_unverified' };
  if (isHistoryId(thread.arrival_history_id) && BigInt(thread.arrival_history_id) > BigInt(removal.id)) {
    return { action: 'apply' };
  }
  return { action: 'dismiss', historyId: removal.id };
}

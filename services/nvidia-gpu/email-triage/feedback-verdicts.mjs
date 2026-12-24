export function collectFeedback(neededPages, noActionPages) {
  const feedback = new Map();
  for (const [pages, verdict] of [[neededPages, 'needed_action'], [noActionPages, 'no_action_needed']]) {
    if (!pages.length || pages.at(-1).nextPageToken) {
      throw new Error('Incomplete Gmail feedback label results');
    }
    for (const page of pages) {
      const messages = page.messages ?? (page.resultSizeEstimate === 0 ? [] : null);
      if (!Array.isArray(messages)) throw new Error('Unexpected Gmail feedback results');
      for (const { id, threadId } of messages) {
        if (typeof id !== 'string' || !/^[\w-]+$/.test(id)
            || typeof threadId !== 'string' || !/^[\w-]+$/.test(threadId)) {
          throw new Error('Unexpected Gmail message identifiers');
        }
        const current = feedback.get(id);
        if (current && current.thread_id !== threadId) throw new Error('Inconsistent Gmail thread identifiers');
        feedback.set(id, { message_id: id, thread_id: threadId,
          verdict: current && current.verdict !== verdict ? 'conflict' : verdict });
      }
    }
  }
  return [...feedback.values()].sort((a, b) => a.message_id.localeCompare(b.message_id));
}

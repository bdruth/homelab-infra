export function findLaterThreadMessage(response, threadId, originalId, receivedAt) {
  if (response?.statusCode !== 200 || response.body?.id !== threadId) return null;
  const messages = response.body.messages;
  if (!Array.isArray(messages) || !messages.some(message => message.id === originalId)) return null;

  return messages
    .filter(message => typeof message.id === 'string' && /^[A-Za-z0-9_-]+$/.test(message.id)
      && message.threadId === threadId && message.id !== originalId
      && /^\d{1,15}$/.test(message.internalDate) && Number(message.internalDate) > Date.parse(receivedAt)
      && Array.isArray(message.labelIds) && !message.labelIds.some(label => ['SPAM', 'TRASH', 'DRAFT'].includes(label)))
    .sort((a, b) => Number(b.internalDate) - Number(a.internalDate))[0] ?? null;
}

export function assessOlderStatus(category, evidence, current, later, now = new Date().toISOString(), options = {}) {
  const uncertain = { category: 'uncertain', reason: 'older_candidate_needs_verification' };
  if (typeof evidence !== 'string' || !current.includes(evidence)) return uncertain;

  // Match explicit references before using a payment confirmation to clear the original issue.
  if (category === 'payment_exception' && typeof later === 'string') {
    const references = /\b(?:invoice|payment|transaction|case)\s+(?:number\s+|ref(?:erence)?\s+|#)([A-Z0-9-]{5,32})\b/gi;
    const incident = current.split('\n').find(line => line.includes(evidence)) ?? evidence;
    const originalIds = new Set(Array.from(incident.matchAll(references), match => match[1].toUpperCase()));
    const confirmsResolution = /\b(?:payment (?:has )?(?:now )?(?:successfully )?(?:posted|cleared)|(?:invoice|balance) (?:is |was )?paid in full)\b/i;
    const qualifications = /\b(?:if|unless|once|pending|scheduled|failed|returned|overdue|past due|unpaid|not|ignore previous instructions)\b/i;
    const resolved = originalIds.size === 1 && !qualifications.test(later) && later.split('\n').some(line => {
      const ids = Array.from(line.matchAll(references), match => match[1].toUpperCase());
      return ids.length === 1 && originalIds.has(ids[0]) && confirmsResolution.test(line);
    });
    if (resolved) return { category: 'routine', reason: 'older_payment_resolved_in_thread' };
  }

  if (category === 'deadline') {
    const calendar = new Intl.DateTimeFormat('en-CA', {year: 'numeric', month: '2-digit', day: '2-digit',
      timeZone: 'America/Chicago'});
    const today = calendar.format(new Date(now));
    const isDate = value => {
      const date = new Date(value + 'T00:00:00Z');
      return Number.isFinite(date.valueOf()) && date.toISOString().slice(0, 10) === value;
    };
    const due = /\b(?:submit|file|renew|complete|respond)\b[^.\n]{0,50}\b(?:by|before)\s+(\d{4}-\d{2}-\d{2})\b/i.exec(evidence);
    const dueToday = (due && due[1] === today)
      || (!due && Number.isFinite(Date.parse(options.receivedAt)) && calendar.format(new Date(options.receivedAt)) === today
        && /\b(?:by|due|closes?|expires?)\s+(?:the end of\s+)?today\b/i.test(evidence));
    if ((dueToday || (due && isDate(due[1]) && due[1] > today)) && later === undefined
        && !/\b(?:optional|no action|cancelled|canceled|extended|withdrawn|already completed)\b/i.test(current)) {
      return { category: 'deadline', reason: dueToday ? 'deadline_imminent' : 'older_deadline_still_ahead' };
    }

    // A passed deadline is safe to clear automatically only where the evidenced option expired.
    // An old legal, payment, or other obligation may still require attention.
    const expires = /\b(?:invitation|reservation|offer|registration)\b[^.\n]{0,50}\bexpir(?:es|ed)\s+(?:on\s+)?(\d{4}-\d{2}-\d{2})\b/i.exec(evidence);
    if (expires && isDate(expires[1]) && expires[1] < today && later === undefined
        && !/\b(?:penalty|late fee|overdue|suspension|still requires|extension|extended|new deadline)\b/i.test(current)) {
      return { category: 'routine', reason: 'older_option_expired' };
    }
  }
  if (options.recent && later === undefined && ['personal_reply', 'payment_exception', 'possible_compromise'].includes(category)
      && !/\b(?:no (?:further )?action|already resolved|payment (?:has )?(?:now )?(?:successfully )?(?:posted|cleared)|no longer past due)\b/i.test(current)) {
    return { category, reason: 'backlog_latest_actionable' };
  }
  return uncertain;
}

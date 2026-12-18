import { prepare } from './classifier.mjs';
import { emailHtmlToText } from './html.mjs';

// Some senders put their HTML, style sheet included, in the text/plain part. Tags that make up much of the
// text mean it should be converted like HTML, or it is too long to review.
function looksLikeHtml(text) {
  const tags = text.match(/<\/?[a-z][a-z0-9-]*(?:\s[^<>]*)?>/gi) ?? [];
  return tags.length >= 10 && tags.join('').length >= text.length / 5;
}

// Gmail returns inline MIME bodies as base64url. Read only within the current message.
export function normalizeGmailMessage(message, maxBytes = 256 * 1024) {
  if (typeof message?.id !== 'string' || !message.id
      || typeof message.threadId !== 'string' || !message.threadId) {
    throw new Error('Gmail response lacks message or thread ID.');
  }
  const timestamp = typeof message.internalDate === 'string' && /^\d{1,15}$/.test(message.internalDate)
    ? Number(message.internalDate) : NaN;
  if (!Number.isFinite(timestamp) || timestamp < 0) {
    throw new Error('Gmail response lacks a valid internal date.');
  }

  const root = message.payload;
  const subject = root?.headers?.find(header => header.name?.toLowerCase() === 'subject')?.value;
  const empty = { body: '', bytes: 0, quoted: false, truncated: false, format: null };
  const limited = reason => ({ ...empty, truncated: true, reason });
  const byteLimit = limited('mime_bytes_limit');
  const structureLimit = limited('mime_structure_limit');
  let visited = 0;

  function collect(part, depth) {
    if (++visited > 128 || depth > 20) return structureLimit;
    if (!part || part.filename || part.body?.attachmentId) return empty;
    const mime = part.mimeType?.toLowerCase() ?? '';
    if (mime === 'multipart/alternative' && Array.isArray(part.parts)) {
      if (part.parts.length > 128 - visited) return structureLimit;
      // Try the plain representation first. Preserve a size failure if no representation can be used.
      let fallback = empty;
      let quoteOnly;
      const children = [...part.parts].sort((a, b) =>
        Number(b?.mimeType?.toLowerCase() === 'text/plain') - Number(a?.mimeType?.toLowerCase() === 'text/plain'));
      for (const child of children) {
        const result = collect(child, depth + 1);
        if (result.body.replace(/[\u0000-\u001F\u007F]/g, '').trim()) {
          if (prepare(result).review !== 'quoted_or_empty') return result;
          quoteOnly ??= result;
        }
        if (result.truncated || (result.quoted && !fallback.truncated)) fallback = result;
      }
      return quoteOnly ?? fallback;
    }
    if (mime.startsWith('multipart/') && Array.isArray(part.parts)) {
      let combined = empty;
      for (const child of part.parts) {
        const result = collect(child, depth + 1);
        const bytes = combined.bytes + result.bytes;
        if (result.truncated) return result;
        if (bytes > maxBytes) return byteLimit;
        combined = {
          body: [combined.body, result.body].filter(Boolean).join('\n'),
          bytes,
          quoted: combined.quoted || result.quoted,
          truncated: false,
          format: combined.format ?? result.format,
        };
      }
      return combined;
    }
    const encoded = part.body?.data;
    if (!['text/plain', 'text/html'].includes(mime) || typeof encoded !== 'string') return empty;
    if (encoded.length > Math.ceil(maxBytes / 3) * 4) return byteLimit;
    if (!/^[A-Za-z0-9_-]*={0,2}$/.test(encoded)) throw new Error('Invalid inline Gmail body');
    const decoded = Buffer.from(encoded, 'base64url');
    if (decoded.length > maxBytes) return byteLimit;
    const text = decoded.toString('utf8');
    const extracted = mime === 'text/html' || looksLikeHtml(text) ? emailHtmlToText(text) : { body: text, quoted: false };
    return { ...extracted, bytes: decoded.length, truncated: false, format: mime };
  }

  let result;
  try {
    result = collect(root, 0);
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
    result = limited('html_structure_limit');
  }

  return {
    messageId: message.id,
    threadId: message.threadId,
    receivedAt: new Date(timestamp).toISOString(),
    body: result.body,
    subject: typeof subject === 'string' ? subject : '',
    quoted: result.quoted,
    truncated: result.truncated,
    extractionReason: result.reason,
    format: result.format,
  };
}

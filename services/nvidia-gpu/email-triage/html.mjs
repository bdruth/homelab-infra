import { parse } from 'parse5';

const excludedTags = new Set([
  'head', 'script', 'style', 'template', 'noscript', 'iframe', 'object', 'embed', 'svg', 'math', 'video', 'audio',
  'img', 'input', 'select', 'textarea', 'button',
]);
const blockTags = new Set([
  'address', 'article', 'aside', 'blockquote', 'br', 'dd', 'div', 'dl', 'dt', 'footer', 'h1', 'h2', 'h3',
  'h4', 'h5', 'h6', 'header', 'hr', 'li', 'main', 'ol', 'p', 'pre', 'section', 'table', 'tr', 'ul',
]);
const hiddenClasses = /(?:^|\s)(?:preheader|pre-header|hidden-preview|email-preheader)(?:\s|$)/i;
const quotedClasses = /(?:^|\s)(?:gmail_quote|gmail_attr|yahoo_quoted|moz-cite-prefix|protonmail_quote)(?:\s|$)/i;
const hiddenStyle = /(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|opacity\s*:\s*0(?:\.0+)?|mso-hide\s*:\s*all)\s*(?:!important\s*)?(?:;|$)/i;
const collapsedStyle = /(?:^|;)\s*(?:height|max-height)\s*:\s*0(?:px|em|rem|%)?\s*(?:!important\s*)?(?:;|$)/i;
const clippedStyle = /(?:^|;)\s*overflow(?:-y)?\s*:\s*(?:hidden|clip)\s*(?:!important\s*)?(?:;|$)/i;

export function emailHtmlToText(html) {
  const document = parse(html, { scriptingEnabled: false });
  const text = [];
  let visited = 0;
  let quoted = false;
  let pastReplyBoundary = false;

  function walk(node, depth) {
    if (pastReplyBoundary) return;
    if (++visited > 10000 || depth > 64) throw new RangeError('HTML exceeds extraction limits');
    if (node.nodeName === '#text') {
      text.push(node.value.replace(/[\t\r\n\f ]+/g, ' '));
      return;
    }
    const tag = node.tagName;
    if (excludedTags.has(tag)) return;
    const attributes = new Map(node.attrs?.map(({ name, value }) => [name, value]));
    const classes = attributes.get('class') ?? '';
    const style = (attributes.get('style') ?? '').replace(/\/\*[\s\S]*?\*\//g, '');
    if (attributes.has('hidden') || attributes.get('aria-hidden')?.toLowerCase() === 'true'
      || hiddenClasses.test(classes) || hiddenStyle.test(style) || (collapsedStyle.test(style) && clippedStyle.test(style))) {
      text.push(' ');
      return;
    }
    const id = attributes.get('id')?.toLowerCase();
    if (id === 'divrplyfwdmsg' || id === 'replyforwardmessage') {
      quoted = true;
      pastReplyBoundary = true;
      return;
    }
    if (tag === 'blockquote' || attributes.get('type')?.toLowerCase() === 'cite' || quotedClasses.test(classes)) {
      quoted = true;
      text.push('\n');
      return;
    }
    const block = blockTags.has(tag);
    if (block) text.push('\n');
    for (const child of node.childNodes ?? []) walk(child, depth + 1);
    if (block) text.push('\n');
    if (tag === 'td' || tag === 'th') text.push(' ');
  }

  walk(document, 0);
  return { body: text.join(''), quoted };
}

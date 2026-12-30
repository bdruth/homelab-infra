"""PDF download for the pinned AppFlowy Web client. All state is per request."""
import html
import http.client
import io
import json
import logging
import re
import traceback
from http import HTTPStatus
from urllib.parse import parse_qs, quote, unquote, urlsplit

import pycrdt as y
from PIL import Image
from weasyprint import HTML
from weasyprint.urls import URLFetcher, URLFetcherResponse

UUID = r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
ROUTE = re.compile(rf'/api/export/view/({UUID})/({UUID})/pdf')
ORIGIN = 'https://appflowy.cusack-ruth.name'
MIB = 1024 * 1024
logging.getLogger('weasyprint').disabled = True

CSS = """
@page {
  size: Letter; margin: .65in .68in .75in;
  @bottom-left { content: string(title); color: #516a69; font: 8pt Lato; }
  @bottom-right { content: counter(page) "   /   " counter(pages); color: #516a69; font: 9pt Lato; }
}
body { margin:0; font:11pt/1.42 Lato, sans-serif; color:#1f303a; overflow-wrap:anywhere }
article + article { break-before:page }
header { string-set: title content(); font-size:23pt; font-weight:800; line-height:1.17;
         border-bottom:2pt solid #27675f; padding-bottom:9pt; margin-bottom:13pt }
header,h1,h2,h3,h4,h5,h6 { break-after:avoid }
h1,h2,h3,h4,h5,h6 { line-height:1.2; margin:13pt 0 5pt; color:#185951 }
h1 { font-size:18pt } h2 { font-size:15pt } h3 { font-size:13pt }
h4,h5,h6 { font-size:11.5pt }
p,ul,ol { margin:0 0 6pt } ul,ol { padding-left:18pt }
li { margin:2.5pt 0 } li::marker { color:#286960 }
p,li,figure,tr { break-inside:avoid } .run,pre {white-space:pre-wrap}
a { color:#125e76 } code { font:9.7pt "DejaVu Sans Mono"; background:#e5f0ec; padding:1pt 3pt }
.run code { display:inline-block; max-width:100% }
pre,aside,blockquote { padding:7pt 10pt; background:#f1f6f5; border-left:2pt solid #4e8982; margin:8pt 0 }
table { width:100%; border-collapse:collapse; table-layout:fixed }
td { border:.6pt solid #b3c9c4; padding:4pt }
figure { margin:8pt 0 12pt; text-align:center }
img { max-width:100%; max-height:7.4in; object-fit:contain }
small { color:#526866 }
"""


class Failure(Exception):
    def __init__(self, status):
        self.status = status


def escape(value):
    return html.escape(str(value or ''))


def link(url, label):
    if isinstance(url, str) and re.match(r'^(https?://|mailto:|tel:)', url, re.I):
        return f'<a href="{escape(url)}">{label}</a>'
    return label


class Images(URLFetcher):
    """WeasyPrint only gets generated resource names, never a general URL loader."""
    def __init__(self):
        super().__init__()
        self.items = {}

    def fetch(self, url, headers=None):
        data, mime = self.items[url]
        return URLFetcherResponse(url, body=data, headers={'Content-Type': mime})


class Export:
    def __init__(self, workspace, auth, options):
        self.workspace = workspace
        self.auth = auth
        self.images = Images()
        self.cache = {}
        self.pages = {}
        self.remaining = 48 * MIB
        self.blocks = 0
        self.with_images = options.get('include_images', ['true']) == ['true']
        self.depth = 0
        if options.get('include_nested') == ['true']:
            depth = options.get('max_depth', ['2'])[0]
            if depth not in ('0', '1', '2'):
                raise Failure(400)
            self.depth = int(depth)

    def read(self, path, limit):
        # No arbitrary destinations, redirects, proxy variables or credential store.
        conn = http.client.HTTPConnection('appflowy_cloud', 8000, timeout=6)
        try:
            conn.request('GET', path, headers={'Authorization': self.auth, 'client-version': 'web'})
            response = conn.getresponse()
            if response.status != 200:
                raise Failure(response.status if response.status in (401, 403, 404, 429) else 502)
            size = min(self.remaining, limit)
            data = response.read(size + 1)
            if len(data) > size:
                raise Failure(413)
            self.remaining -= len(data)
            return data
        finally:
            conn.close()

    def api(self, route):
        reply = json.loads(self.read(f'/api/workspace/{self.workspace}/{route}', 12 * MIB))
        if reply.get('code') != 0 or not isinstance(reply.get('data'), dict):
            raise Failure(403)
        return reply['data']

    def image(self, attrs):
        if not self.with_images:
            return ''
        src = attrs.get('url') or ''
        if src not in self.cache:
            if len(self.cache) >= 48:
                raise Failure(413)
            self.cache[src] = self.load_image(src)
        key = self.cache[src]
        if not key:
            return '<p><small>[Image unavailable]</small></p>'
        width = attrs.get('width')
        size = f' style="width:{int(width)}px"' if isinstance(width, (int, float)) and 1 < width < 700 else ''
        return f'<figure><img src="{key}"{size}></figure>'

    def load_image(self, src):
        if not (src.startswith(ORIGIN + '/') or src.startswith('/api/')):
            return None
        path = unquote(urlsplit(src).path)
        prefix = f'/api/file_storage/{self.workspace}/'
        if not re.fullmatch(prefix + r'(?:v1/blob/[\w-]+|blob)/[a-zA-Z0-9_+=.-]+', path, re.ASCII):
            return None
        if path.rsplit('/', 1)[-1] in ('.', '..'):
            return None
        try:
            data = self.read(quote(path, safe='/='), 12 * MIB)
            with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP', 'GIF', 'BMP']) as img:
                if img.width * img.height > 18_000_000:
                    return None
                img.verify()
                mime = Image.MIME[img.format]
        except Failure as error:
            if error.status not in (403, 404):
                raise
            return None
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return None
        key = f'memory:image-{len(self.images.items)}'
        self.images.items[key] = (data, mime)
        return key

    def rich(self, runs, refs):
        result = []
        for value, marks in runs:
            marks = marks or {}
            mention = marks.get('mention') or {}
            dest = marks.get('href') or mention.get('url')
            page = mention.get('page_id')
            if isinstance(dest, str):
                match = re.fullmatch(rf'{re.escape(ORIGIN)}/app/{self.workspace}/({UUID})(?:[?#].*)?', dest)
                if match:
                    page = match[1]
            if isinstance(page, str) and re.fullmatch(UUID, page):
                refs.append(page)
                dest = f'{ORIGIN}/app/{self.workspace}/{page}'
            label = mention.get('date') or mention.get('name') or mention.get('url')
            run = escape(label or ('Linked page' if mention and page else value))
            run = re.sub(r'\r\n|[\r\n\v\u2028\u2029]', '<br>', run)
            for attr, tag in [('bold', 'b'), ('italic', 'i'), ('underline', 'u'),
                              ('strikethrough', 's'), ('code', 'code')]:
                if marks.get(attr):
                    run = f'<{tag}>{run}</{tag}>'
            result.append(link(dest, run))
        return '<span class="run">' + ''.join(result) + '</span>'

    def body(self, state, refs):
        doc = y.Doc()
        doc.apply_update(state)
        root = doc.get('data', type=y.Map)['document']
        meta, blocks = root['meta'], root['blocks']
        visited = set()

        def children(parent, level):
            out = []
            current = None
            relation = blocks[parent]['children']
            child_ids = meta['children_map'].get(relation)
            if child_ids is None and level == 0:
                raise Failure(422)
            for key in child_ids or ():
                self.blocks += 1
                if self.blocks > 6000 or level > 48 or key in visited:
                    raise Failure(413)
                visited.add(key)
                block = blocks[key]
                if block['parent'] != parent:
                    raise Failure(422)
                kind = block['ty']
                data = json.loads(block.get('data') or '{}')
                group = {'numbered_list': 'ol', 'bulleted_list': 'ul'}.get(kind)
                if group != current:
                    if current:
                        out.append(f'</{current}>')
                    if group:
                        out.append(f'<{group}>')
                    current = group
                tid = block.get('external_id')
                # Empty text blocks can have an external ID without a Y.Text.
                # Older imports may keep a delta directly on the block.
                shared = meta['text_map'].get(tid) if tid and block.get('external_type') == 'text' else None
                if shared is not None:
                    text = self.rich(shared.diff(), refs)
                else:
                    delta = data.get('delta') or []
                    if isinstance(delta, str):
                        delta = json.loads(delta)
                    runs = [(op.get('insert', ''), op.get('attributes')) for op in delta]
                    text = self.rich(runs, refs) if runs else ''
                inner = children(key, level + 1)
                if group:
                    out.append(f'<li>{text}{inner}</li>')
                    continue
                if kind == 'image':
                    out.append(self.image(data))
                elif kind == 'multi_image':
                    out.extend(self.image(item) for item in data.get('images', []))
                elif kind == 'divider':
                    out.append('<hr>')
                elif kind in ('simple_table', 'simple_table_row', 'simple_table_cell'):
                    tag = {'simple_table': 'table', 'simple_table_row': 'tr', 'simple_table_cell': 'td'}[kind]
                    out.append(f'<{tag}>{text}{inner}</{tag}>')
                    continue
                else:
                    tag = {'quote': 'blockquote', 'callout': 'aside', 'code': 'pre'}.get(kind, 'p')
                    if kind == 'heading':
                        tag = 'h' + str(max(1, min(6, int(data.get('level', 2)))))
                    elif kind == 'todo_list':
                        text = ('☑ ' if data.get('checked') else '☐ ') + text
                    elif kind in ('file', 'link_preview'):
                        text = link(data.get('url'), escape(data.get('name') or data.get('url')))
                    elif kind == 'math_equation':
                        text = escape(data.get('formula'))
                    elif kind in ('page', 'sub_page', 'link_to_page'):
                        target = data.get('view_id') or data.get('page_id')
                        if target:
                            refs.append(target)
                        text = text or escape(data.get('name') or 'Linked page')
                    elif not text and not inner and kind != 'paragraph':
                        text = f'<small>[{escape(kind)}]</small>'
                    out.append(f'<{tag}>{text}</{tag}>')
                out.append(inner)
            if current:
                out.append(f'</{current}>')
            return ''.join(out)

        return children(root['page_id'], 0)

    def render(self, first):
        pending = [(first, 0)]
        visited = set()
        while pending:
            view, level = pending.pop(0)
            if not isinstance(view, str) or not re.fullmatch(UUID, view) or view in visited:
                continue
            if len(visited) >= 16:
                raise Failure(413)
            visited.add(view)
            page = self.api('page-view/' + view)
            info = page['view']
            if info['view_id'] != view:
                raise Failure(403)
            if info['layout'] != 0:
                if level == 0:
                    raise Failure(422)
                continue
            title = info['name'] or 'Untitled'
            refs = []
            content = self.body(bytes(page['data']['encoded_collab']), refs)
            self.pages[view] = (title, f'<article><header>{escape(title)}</header>{content}</article>')
            if level < self.depth:
                folder = self.api(f'folder?root_view_id={view}&depth=1')
                if folder['view_id'] != view:
                    raise Failure(403)
                refs.extend(c['view_id'] for c in folder['children']
                            if c['layout'] == 0 and not c.get('is_space') and c.get('parent_view_id') == view)
                pending.extend((ref, level + 1) for ref in dict.fromkeys(refs))
        name = self.pages[first][0]
        parts = ''.join(body for _, body in self.pages.values())
        source = f'<!doctype html><meta charset="utf-8"><title>{escape(name)}</title><style>{CSS}</style>{parts}'
        return name, HTML(string=source, url_fetcher=self.images).write_pdf()


def application(environ, start_response):
    headers = [('Cache-Control', 'private, no-store'), ('X-Content-Type-Options', 'nosniff')]
    try:
        match = ROUTE.fullmatch(environ.get('PATH_INFO', ''))
        if not match:
            raise Failure(404)
        if environ.get('REQUEST_METHOD') != 'POST':
            raise Failure(405)
        auth = environ.get('HTTP_AUTHORIZATION', '')
        if not re.fullmatch(r'Bearer [A-Za-z0-9._~-]{1,8192}', auth):
            raise Failure(401)
        options = parse_qs(environ.get('QUERY_STRING', ''), max_num_fields=12)
        name, pdf = Export(match[1], auth, options).render(match[2])
        safe = re.sub(r'[\x00-\x1f/\\:\x7f]', '_', name).strip(' .')[:60] or 'Document'
        headers += [('Content-Type', 'application/pdf'), ('Content-Length', str(len(pdf))),
                    ('Content-Disposition', "attachment; filename*=UTF-8''" + quote(safe) + '.pdf')]
        start_response('200 OK', headers)
        return [pdf]
    except Failure as error:
        status = error.status
    except Exception as error:
        # Never log request paths, authorization, page data or exception messages.
        lines = [str(line) for frame, line in traceback.walk_tb(error.__traceback__)
                 if frame.f_code.co_filename == __file__]
        logging.error('PDF export failed (%s) at %s', type(error).__name__, '/'.join(lines))
        status = 502
    start_response(f'{status} {HTTPStatus(status).phrase}', headers + [('Content-Type', 'text/plain')])
    return [b'Could not export this page.']

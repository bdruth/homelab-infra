"""Offline tests. The fixture has no real workspace IDs or login tokens."""
import io
import json
import unittest
from unittest.mock import patch

import pycrdt as y
from PIL import Image

from export_pdf import Export, Failure, ORIGIN, application

WORK = '00000000-0000-4000-8000-000000000001'
VIEW = '00000000-0000-4000-8000-000000000002'
CHILD = '00000000-0000-4000-8000-000000000003'
PATH = f'/api/export/view/{WORK}/{VIEW}/pdf'
BLOB = f'/api/file_storage/{WORK}/v1/blob/{VIEW}/example=.png'


def fixture():
    doc = y.Doc()
    root = doc.get('data', type=y.Map)
    entries = [
        ('heading', {'level': 2}, 'Wi-Fi'),
        ('paragraph', {}, 'Network Name: '),
        ('image', {'url': ORIGIN + BLOB.replace('-', '%2D'), 'width': 155}, ''),
        ('numbered_list', {}, 'A step with <a literal tag> and an ampersand &'),
        ('numbered_list', {}, 'Another step'),
    ]
    blocks = {'root': y.Map({'ty': 'page', 'children': 'root'})}
    children, texts = {}, {}
    for i, (kind, data, text) in enumerate(entries):
        key = str(i)
        blocks[key] = y.Map({'ty': kind, 'children': key, 'data': json.dumps(data),
                             'parent': 'root', 'external_type': 'text', 'external_id': key})
        children[key] = y.Array([])
        texts[key] = y.Text(text)
    children['root'] = y.Array(list(texts))
    root['document'] = y.Map({'page_id': 'root', 'blocks': y.Map(blocks),
                              'meta': y.Map({'children_map': y.Map(children), 'text_map': y.Map(texts)})})
    text = root['document']['meta']['text_map']['1']
    text.insert(len(text), 'Example Guest', {'bold': True, 'italic': True})
    text.insert(len(text), '\nNetwork Password: ', {})
    text.insert(len(text), 'synthetic.example', {'code': True})
    return list(doc.get_update())


def fake_read(self, path, limit):
    if path == BLOB:
        file = io.BytesIO()
        Image.new('RGB', (360, 240), '#24687b').save(file, 'PNG')
        return file.getvalue()
    if path.startswith(f'/api/workspace/{WORK}/page-view/'):
        view = path.split('/')[-1]
        assert view in (VIEW, CHILD)
        title = 'Front & back' if view == VIEW else 'Linked document'
        return json.dumps({'code': 0, 'data': {'view': {'view_id': view, 'layout': 0, 'name': title},
                                               'data': {'encoded_collab': fixture()}}}).encode()
    if path.startswith(f'/api/workspace/{WORK}/folder?root_view_id='):
        view = VIEW if VIEW in path else CHILD
        other = VIEW if view == CHILD else CHILD
        return json.dumps({'code': 0, 'data': {'view_id': view, 'children': [
            {'view_id': other, 'layout': 0, 'parent_view_id': view}]}}).encode()
    raise AssertionError('unexpected upstream route')


def request(auth='Bearer test', query='', method='POST', path=PATH):
    headers = []
    body = b''.join(application({'HTTP_AUTHORIZATION': auth, 'QUERY_STRING': query,
                                 'REQUEST_METHOD': method, 'PATH_INFO': path},
                                lambda status, fields: headers.extend([int(status[:3]), dict(fields)])))
    return *headers, body


class Tests(unittest.TestCase):
    @patch.object(Export, 'read', fake_read)
    def test_pdf(self):
        status, headers, pdf = request(query='include_nested=true&max_depth=2')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'application/pdf')
        self.assertIn('no-store', headers['Cache-Control'])
        self.assertIn('Front%20%26%20back.pdf', headers['Content-Disposition'])
        self.assertTrue(pdf.startswith(b'%PDF-'))
        self.assertEqual(int(headers['Content-Length']), len(pdf))

    @patch.object(Export, 'read', fake_read)
    def test_nested_images_and_cycles(self):
        export = Export(WORK, 'Bearer test', {'include_nested': ['true']})
        export.render(VIEW)
        self.assertEqual(list(export.pages), [VIEW, CHILD])
        self.assertEqual(len(export.images.items), 1)
        body = export.pages[VIEW][1]
        self.assertIn('<br>Network Password: ', body)
        self.assertIn('<code>synthetic.example</code>', body)
        self.assertIn('&lt;a literal tag&gt;', body)
        self.assertIn('width:155px', body)
        self.assertIn('<ol><li>', body)

    @patch.object(Export, 'read', fake_read)
    def test_single_page(self):
        export = Export(WORK, 'Bearer test', {'include_nested': ['false'], 'include_images': ['false']})
        export.render(VIEW)
        self.assertEqual(list(export.pages), [VIEW])
        self.assertFalse(export.images.items)

    @patch.object(Export, 'read', side_effect=AssertionError('no request expected'))
    def test_rejections(self, read):
        self.assertEqual(request(auth='')[0], 401)
        self.assertEqual(request(method='GET')[0], 405)
        self.assertEqual(request(path='/api/export/workspace')[0], 404)
        self.assertEqual(request(query='include_nested=true&max_depth=5')[0], 400)
        export = Export(WORK, 'Bearer test', {})
        for src in ('file:///etc/passwd', 'https://example.org'+BLOB, ORIGIN+BLOB.replace(WORK, CHILD),
                    ORIGIN+BLOB+'/..', ORIGIN+BLOB.replace('example=.png', '%2E%2E'), '//example.org'+BLOB):
            self.assertIsNone(export.load_image(src))
        read.assert_not_called()

    def test_empty_text_and_legacy_delta(self):
        doc = y.Doc()
        doc.apply_update(bytes(fixture()))
        root = doc.get('data', type=y.Map)['document']
        del root['meta']['text_map']['2']
        del root['meta']['text_map']['3']
        del root['meta']['children_map']['2']
        root['blocks']['3']['data'] = json.dumps({'delta': [{'insert': 'Inline content'}]})
        export = Export(WORK, 'Bearer test', {'include_images': ['false']})
        body = export.body(doc.get_update(), [])
        self.assertIn('Inline content', body)
        self.assertIn('Another step', body)

    def test_refused_child_fails_closed(self):
        def deny_child(export, path, limit):
            if '/page-view/' + CHILD in path:
                raise Failure(403)
            return fake_read(export, path, limit)
        with patch.object(Export, 'read', deny_child):
            status, _, body = request(query='include_nested=true')
            self.assertEqual(status, 403)
            self.assertNotIn(b'%PDF', body)

    @patch('export_pdf.http.client.HTTPConnection')
    def test_redirect_not_followed(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.status = 302
        self.assertEqual(request()[0], 502)
        conn.request.assert_called_once_with('GET', f'/api/workspace/{WORK}/page-view/{VIEW}',
                                            headers={'Authorization': 'Bearer test', 'client-version': 'web'})
        conn.close.assert_called_once()

    @patch.object(Export, 'read', return_value=b'{"code":101,"message":"private error"}')
    def test_nonzero_code(self, read):
        status, _, body = request()
        self.assertEqual(status, 403)
        self.assertNotIn(b'private error', body)


if __name__ == '__main__':
    unittest.main()

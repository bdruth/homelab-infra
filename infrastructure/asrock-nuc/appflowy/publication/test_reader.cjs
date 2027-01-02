// Exercise the deployed njs handler with synthetic Cloud replies. No server needed.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const {test} = require('node:test');
const source = fs.readFileSync(__dirname + '/serve.js', 'utf8')
    .replace("import fs from 'fs';", '').replace('export default {snapshot};', 'snapshot');
const id = '00000000-0000-4000-8000-000000000001';
const pin = {published: '2026-12-30T10:12:34.123000Z', edited: 42};
const page = {view: {viewId: id}, namespace: 'work', publishName: 'site'};
const raw = JSON.stringify(page).replace(/}$/, ',"number":9123456789012345678}');

async function request(opts = {}) {
    const file = '/site/pages/' + id + '.json';
    const handler = vm.runInNewContext(source, {fs: {
        existsSync: name => name === file && !opts.missing,
        readFileSync: name => {
            assert.equal(name, file);
            return JSON.stringify(pin) + '\n' + (opts.raw || raw);
        }
    }});
    const view = {view_id: id, layout: 0, last_edited_time: 42, ...opts.view};
    const info = {publish_timestamp: '2026-12-30T10:12:34.123Z', unpublished_timestamp: null,
        namespace: 'work', publish_name: 'site', view_id: id, ...opts.info};
    return handler({
        method: opts.method || 'GET', uri: '/api/workspace/v2/published/work/site/snapshot',
        headersOut: {}, error() {},
        async subrequest(path, options) {
            assert.equal(options.method, 'GET');
            const first = path === '/_metadata/site';
            if (!first) assert.equal(path, '/_status/' + id);
            return {status: opts.failure === path ? 503 : 200,
                responseText: JSON.stringify({code: 0, data: first ? {view} : info})};
        },
        return(status, body) {
            assert.equal(this.headersOut['Cache-Control'], 'no-store');
            return {status, body};
        }
    });
}

test('verified publication preserves original bytes and 64-bit values', async () => {
    for (const method of ['GET', 'HEAD']) {
        const result = await request({method});
        assert.equal(result.status, 200);
        assert.ok(result.body.includes(raw));
    }
});
test('withdrawn or changed publication never serves stored bytes', async () => {
    for (const info of [{unpublished_timestamp: pin.published}, {namespace: 'other'},
        {publish_name: 'new'}, {publish_timestamp: '2026-12-30T10:12:34.123001Z'}, {view_id: 'other'}]) {
        assert.equal((await request({info})).status, 404);
    }
});
test('failed native checks, wrong document and malformed files fail closed', async () => {
    for (const opts of [{failure: '/_status/' + id}, {failure: '/_metadata/site'},
        {missing: true}, {view: {layout: 1}}, {view: {last_edited_time: 43}},
        {view: {view_id: '../other'}}, {raw: raw.replace('work', 'other')},
        {raw: raw.replace(id, 'other')}, {raw: '{'}, {method: 'POST'}]) {
        const result = await request(opts);
        assert.ok(result.status >= 400);
        assert.equal(result.body, undefined);
    }
});

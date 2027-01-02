import fs from 'fs';

// The Cloud API trims fractional seconds in groups of three.
function utc(value) {
    if (typeof value !== 'string' ||
        !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z$/.test(value)) throw Error('timestamp');
    return value.replace(/(\.\d*?)0+Z$/, '$1Z').replace(/\.Z$/, 'Z');
}

async function snapshot(r) {
    r.headersOut['Cache-Control'] = 'no-store';
    if (r.method !== 'GET' && r.method !== 'HEAD') return r.return(405);
    try {
        // Resolve the name with Cloud. Only a validated UUID can select a file.
        const parts = r.uri.split('/');
        const namespace = parts[5];
        const slug = parts[6];
        if (!/^[A-Za-z0-9._~-]+$/.test(slug) || slug === '.' || slug === '..') return r.return(404);
        const meta = await r.subrequest('/_metadata/' + slug, {method: 'GET', args: ''});
        if (meta.status !== 200) return r.return(404);
        const current = JSON.parse(meta.responseText);
        const view = current.data && current.data.view;
        if (current.code !== 0 || !view || view.layout !== 0 ||
            !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(view.view_id)) return r.return(404);

        // One atomic read ties publication identity to the exact document bytes.
        const file = '/site/pages/' + view.view_id + '.json';
        if (!fs.existsSync(file)) return r.return(404);
        const record = fs.readFileSync(file, 'utf8');
        const split = record.indexOf('\n');
        const pin = JSON.parse(record.slice(0, split));
        const raw = record.slice(split + 1);
        const page = JSON.parse(raw);
        if (!Number.isSafeInteger(pin.edited) || pin.edited <= 0 ||
            pin.edited !== view.last_edited_time || page.view.viewId !== view.view_id ||
            page.namespace !== namespace || page.publishName !== slug) return r.return(404);

        // Check publication status again after reading. Never serve on a failed check.
        const info = await r.subrequest('/_status/' + view.view_id, {method: 'GET', args: ''});
        if (info.status !== 200) return r.return(404);
        const result = JSON.parse(info.responseText);
        const published = result.data;
        if (result.code !== 0 || !published || published.unpublished_timestamp !== null ||
            published.view_id !== view.view_id || published.namespace !== namespace ||
            published.publish_name !== slug ||
            utc(published.publish_timestamp) !== utc(pin.published)) return r.return(404);

        r.headersOut['Content-Type'] = 'application/json; charset=utf-8';
        // Preserve the original JSON bytes, including 64-bit identifiers.
        return r.return(200, '{"code":0,"message":"Operation completed successfully.","data":' + raw + '}');
    } catch (error) {
        r.error('Cannot verify AppFlowy publication');
        return r.return(503);
    }
}

export default {snapshot};

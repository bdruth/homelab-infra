import fs from 'fs';

async function snapshot(r) {
    r.headersOut['Cache-Control'] = 'no-store';
    if (r.method !== 'GET' && r.method !== 'HEAD') return r.return(405);

    try {
        const publishedAt = r.variables.snapshot_published_at;
        const lastEdited = Number(r.variables.snapshot_last_edited);
        if (!publishedAt || !Number.isSafeInteger(lastEdited) || lastEdited <= 0) return r.return(503);

        const info = await r.subrequest('/_status', {method: 'GET', args: ''});
        if (info.status !== 200) return r.return(404);

        const result = JSON.parse(info.responseText);
        const published = result.data;
        const raw = fs.readFileSync('/site/document.json', 'utf8');
        const page = JSON.parse(raw);
        if (result.code !== 0 || !published || published.unpublished_timestamp !== null ||
            published.view_id !== page.view.viewId || published.namespace !== page.namespace ||
            published.publish_name !== page.publishName ||
            published.publish_timestamp !== publishedAt) return r.return(404);

        const meta = await r.subrequest('/_metadata', {method: 'GET', args: ''});
        if (meta.status !== 200) return r.return(404);

        const current = JSON.parse(meta.responseText);
        if (current.code !== 0 || !current.data ||
            current.data.view.view_id !== published.view_id ||
            current.data.view.last_edited_time !== lastEdited) return r.return(404);

        r.headersOut['Content-Type'] = 'application/json; charset=utf-8';
        // Preserve the original JSON bytes, including 64-bit identifiers.
        return r.return(200, '{"code":0,"message":"Operation completed successfully.","data":' + raw + '}');
    } catch (error) {
        r.error('Cannot verify AppFlowy publication');
        return r.return(503);
    }
}

export default {snapshot};

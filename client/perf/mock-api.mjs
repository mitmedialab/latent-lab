// Tiny HTTP mock of the app server for the perf harness. vite preview
// proxies /mock-api/* to it (see vite.config.mjs), so the page talks to a
// same-origin API over plain HTTP — much faster than fulfilling multi-MB
// responses through CDP request interception.
import http from 'node:http';
import { buildSyntheticAtlas } from './atlas.mjs';

// `atlas: true` serves a thumbnail atlas for the dataset (perf/atlas.mjs) the
// way the app server does — the PNG `no-cache`, like
// `serve_atlas_image` — so the thumbnail layers load a real texture;
// `stats.atlasFetches` counts the PNG downloads (perf/thumbnails.mjs).
// `mail: true` makes the dataset an Apple Mail landscape and serves
// `item-cards` (the cards a filescape mail map draws for the messages in
// view) with synthetic senders, and turns the synthetic `sisters` groups
// into conversation threads — for a visual check of that lane.
export function startMockApi(ds, port, { log = () => {}, atlas = false, mail = false } = {}) {
    const slug = ds.dataset.slug;
    const id = ds.dataset.id;
    if (mail) {
        ds.dataset = { ...ds.dataset, source_type: 'apple_mail', data_type: 'live_folder' };
        // Conversations: the synthetic `sisters` groups become threads, each
        // message placed halfway between its own spot and the thread so far
        // (what shared/analysis/threads.py does in embedding space), so the
        // thread lines trace short paths instead of crossing the whole map.
        const threads = new Map();
        for (const r of ds.rows) {
            if (r.sisters == null) continue;
            if (!threads.has(r.sisters)) threads.set(r.sisters, []);
            threads.get(r.sisters).push(r);
        }
        for (const members of threads.values()) {
            members.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : a.object_id - b.object_id));
            for (let k = 1; k < members.length; k++) {
                members[k].x = Number(((members[k].x + members[k - 1].x) / 2).toFixed(5));
                members[k].y = Number(((members[k].y + members[k - 1].y) / 2).toFixed(5));
            }
        }
    }
    const SENDERS = ['Ada Example', 'billing@example.com', 'Grace Sample', 'The Example Team', 'Lin Placeholder', ''];
    const atlasData = atlas ? buildSyntheticAtlas(ds.rows.map((r) => r.object_id)) : null;
    const CHUNK = 500; // default page size when the client sends no limit
    const byId = new Map(ds.rows.map((r) => [r.object_id, r]));
    const cache = new Map();
    const cached = (key, make) => {
        if (!cache.has(key)) cache.set(key, JSON.stringify(make()));
        return cache.get(key);
    };
    const unknown = new Set();
    // Per-page latency (ms) to mimic a real deployment's round trip; the
    // default 0 measures pure client cost. PERF_PAGE_LATENCY_MS=400 makes a
    // 120k load take tens of seconds like the real thing.
    const pageLatency = Number(process.env.PERF_PAGE_LATENCY_MS || 0);
    const stats = { lapjv: 0, lapjvPoints: 0, gridAssignment: 0, atlasFetches: 0 };

    // The organized-grid topic assignment the real server computes from the
    // topic tree: {leafTopic: [object ids]} over EVERY object, plus the
    // hierarchy {parent: {leaf: {}}}. Leaves = the synthetic cluster topics.
    const gridAssignment = () => {
        const byTopic = new Map();
        for (const r of ds.rows) {
            const t = r.cluster_topic;
            if (!byTopic.has(t)) byTopic.set(t, []);
            byTopic.get(t).push(r.object_id);
        }
        const leaves = Array.from(byTopic.keys());
        const hierarchy = {};
        leaves.forEach((leaf, i) => {
            const parent = `parent topic ${i % 8}`;
            (hierarchy[parent] ||= {})[leaf] = {};
        });
        return [Object.fromEntries(byTopic), hierarchy];
    };

    const server = http.createServer((req, res) => {
        const url = new URL(req.url, 'http://localhost');
        const p = url.pathname.replace(/^\/mock-api/, '');
        let bodyText = '';
        req.on('data', (c) => (bodyText += c));
        req.on('end', () => handle(req, res, url, p, bodyText));
    });
    function handle(req, res, url, p, bodyText) {
        const send = (body, status = 200) => {
            const s = typeof body === 'string' ? body : JSON.stringify(body);
            res.writeHead(status, {
                'content-type': 'application/json',
                'content-length': Buffer.byteLength(s),
                'cache-control': 'no-store',
            });
            res.end(s);
        };
        log(req.method, p, url.search);
        if (p === `/dataset/slug/${slug}`) return send(ds.dataset);
        if (p === `/dataset/slug/${slug}/data/bounds`) return send(ds.bounds);
        if (p === `/dataset/slug/${slug}/data`) {
            // Like the server: keyset ranges `after`/`until` over stream_order
            // (= row index + 1 here, so range (lo, hi] is rows[lo..hi)) when
            // the client sends them, else limit/offset paging. `fields=map`
            // is accepted (the synthetic rows already carry only map fields).
            const limit = Math.max(1, Number(url.searchParams.get('limit') || CHUNK));
            const sendPage = (body) =>
                pageLatency > 0 ? setTimeout(() => send(body), pageLatency) : send(body);
            if (url.searchParams.has('after')) {
                const after = Number(url.searchParams.get('after') || 0);
                const until = url.searchParams.has('until')
                    ? Number(url.searchParams.get('until'))
                    : ds.rows.length;
                const end = Math.min(until, after + limit, ds.rows.length);
                return sendPage(cached(`range:${after}:${end}`, () => ds.rows.slice(after, end)));
            }
            const offset = Number(url.searchParams.get('offset') || 0);
            return sendPage(cached(`data:${offset}:${limit}`, () => ds.rows.slice(offset, offset + limit)));
        }
        if (p === `/dataset/slug/${slug}/topics`) return send(cached('topics', () => ds.topics));
        if (p === `/dataset/slug/${slug}/metadata`) {
            // The three views the server serves: ?field=<name> (one field with
            // values), ?fields=summary (every field, no values, stats + a
            // 200-value sample), or the full document.
            const field = url.searchParams.get('field');
            if (field) {
                return send(cached(`metadata:field:${field}`, () => ds.metadata.filter((f) => f.name === field)));
            }
            if (url.searchParams.get('fields') === 'summary') {
                return send(cached('metadata:summary', () =>
                    ds.metadata.map((f) => {
                        const vals = f.values.map((v) => v.value);
                        const out = { ...f, values: [], count: vals.length, sample: vals.slice(0, 200) };
                        if (f.is_numeric) {
                            out.min = Math.min(...vals.slice(0, 50000));
                            out.max = Math.max(...vals.slice(0, 50000));
                            out.all_integers = vals.every((v) => Number.isInteger(v));
                        }
                        return out;
                    })
                ));
            }
            return send(cached('metadata', () => ds.metadata));
        }
        if (p === `/dataset/${slug}/atlas` || p === `/dataset/slug/${slug}/atlas`) {
            if (!atlasData) return send({ atlases: [], metadata: {} });
            return send({
                atlases: [
                    {
                        url: `/dataset/${slug}/atlas/atlas_0.png`,
                        width: atlasData.width,
                        height: atlasData.height,
                        index: 0,
                    },
                ],
                metadata: atlasData.metadata,
            });
        }
        if (atlasData && p === `/dataset/${slug}/atlas/atlas_0.png`) {
            stats.atlasFetches += 1;
            res.writeHead(200, {
                'content-type': 'image/png',
                'content-length': atlasData.png.length,
                'cache-control': 'no-cache',
                'access-control-allow-origin': '*',
            });
            return res.end(atlasData.png);
        }
        if (p === `/dataset/${id}/cluster-labels`) return send(cached('labels', () => ds.clusterLabels));
        if (p === `/dataset/${id}/grid-topic-assignment`) {
            stats.gridAssignment += 1;
            return send(cached('grid-assignment', gridAssignment));
        }
        if (p === `/dataset/${id}/lapjv`) {
            // Identity assignment; the real server solves an n x n LAPJV here.
            let n = 0;
            try {
                n = JSON.parse(bodyText).curr_positions.length;
            } catch {}
            stats.lapjv += 1;
            stats.lapjvPoints += n;
            if (stats.lapjv % 25 === 0) {
                console.log(`[mock-api] lapjv POSTs so far: ${stats.lapjv} (${stats.lapjvPoints} positions)`);
            }
            return send(Array.from({ length: n }, (_, i) => i));
        }
        if (p === '/__stats') return send(stats);
        if (mail && p === `/dataset/${id}/item-cards`) {
            let ids = [];
            try {
                ids = JSON.parse(bodyText).ids;
            } catch {}
            stats.itemCards = (stats.itemCards || 0) + 1;
            return send(
                ids
                    .filter((oid) => byId.has(oid))
                    .map((oid) => {
                        const row = byId.get(oid);
                        return {
                            id: oid,
                            title: row.title ?? '',
                            date: new Date(Date.UTC(2026, oid % 12, 1 + (oid % 27), 9 + (oid % 9), 12)).toISOString(),
                            snippet:
                                'Synthetic message text for the harness: a few sentences that wrap over the lines a card has room for, then stop.',
                            ...(SENDERS[oid % SENDERS.length] ? { sender: SENDERS[oid % SENDERS.length] } : {}),
                            ...(oid % 4 === 0 ? { attachments: 1 + (oid % 3) } : {}),
                            read: oid % 3 === 0 ? 'no' : 'yes',
                            flagged: oid % 7 === 0 ? 'yes' : 'no',
                        };
                    })
            );
        }
        if (p === `/dataset/${id}/settings`) return send(ds.dataset.settings ?? {});
        if (p === `/dataset/${id}/concepts`) return send([]);
        if (p === `/dataset/${id}/data`) return send([]);
        if (p === '/dataset') return send([ds.dataset]);
        if (p === '/reducer') return send(null);
        if (p === '/v1/auth/me' || p === '/v1/auth/ws-token') return send({ detail: 'anonymous' }, 401);
        if (p.startsWith('/object/')) {
            const oid = Number(p.split('/')[2]);
            const row = byId.get(oid);
            return send({
                id: oid,
                title: row?.title ?? '',
                text: row?.text ?? 'Synthetic abstract text for the perf harness.',
                link: row?.link ?? '',
                image: '',
                group: row?.group ?? '',
                datasetId: id,
                date: row?.date ?? '',
            });
        }
        if (p.startsWith('/topic/')) return send([]);
        if (!unknown.has(p)) {
            unknown.add(p);
            console.log(`[mock-api] no route for ${req.method} ${p}`);
        }
        return send({ detail: `mock-api: no route for ${req.method} ${p}` }, 404);
    }
    return new Promise((resolve) => server.listen(port, 'localhost', () => resolve(server)));
}

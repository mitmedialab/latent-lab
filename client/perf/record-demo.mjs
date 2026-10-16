#!/usr/bin/env node
// Records the homescreen guide's demo (client/public/brand/<brand>/demo.webm
// + demo-poster.jpg) for one brand, from the real map page mounted by the
// perf harness against a synthetic dataset re-skinned in that brand's
// vocabulary (video topics and platforms for Algorithmic Mirror, folders of
// files for filescape, patents for the platform).
//
//   node perf/record-demo.mjs --brand platform|mirror|filescape [--points 5000] [--no-build] [--keep-raw]
//
// The tour is what the guide's copy describes, in order: the overview with
// its labels, a pan, a zoom in (labels change scale), a click on a point
// (summary panel), a zoom back out, a colour-by change, and a timeline
// scrub. Headless Chromium renders through SwiftShader (no GPU), so the
// frame rate is what the container manages — run on a machine with a GPU
// for a smoother take. Playwright's screencast is VP8; when an ffmpeg with
// libvpx-vp9 is found (PERF_FFMPEG, or Playwright's own build) the take is
// re-encoded to VP9 at a size fit for a static asset.
import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawn, spawnSync } from 'node:child_process';
import { buildSyntheticDataset } from './synthetic.mjs';
import { startMockApi } from './mock-api.mjs';

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const clientRoot = path.resolve(here, '..');

const args = process.argv.slice(2);
const argValue = (name, fallback) => {
    const i = args.indexOf(name);
    return i >= 0 && args[i + 1] !== undefined ? args[i + 1] : fallback;
};
const BRAND = argValue('--brand', 'platform');
const POINTS = Number(argValue('--points', '5000'));
const NO_BUILD = args.includes('--no-build');
const KEEP_RAW = args.includes('--keep-raw');
const PORT = Number(process.env.PERF_PORT || 4173);
const PLAYWRIGHT = process.env.PLAYWRIGHT_PATH || 'playwright';
const VITE_BIN = path.join(clientRoot, 'node_modules/.pnpm/node_modules/vite/bin/vite.js');
const OUT_DIR = path.join(clientRoot, 'perf', `dist-${BRAND}`);
const PUBLIC_DIR = path.join(clientRoot, 'public', 'brand', BRAND);
const WIDTH = 1280;
const HEIGHT = 720;

if (!['platform', 'mirror', 'filescape'].includes(BRAND)) {
    console.error(`unknown brand ${BRAND}`);
    process.exit(2);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function sh(cmd, cmdArgs, opts = {}) {
    return new Promise((resolve, reject) => {
        const p = spawn(cmd, cmdArgs, { stdio: 'inherit', cwd: clientRoot, ...opts });
        p.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`${cmd} exited ${code}`))));
    });
}

const harnessEnv = () => ({
    ...process.env,
    PERF_PORT: String(PORT),
    PERF_BRAND: BRAND,
    PERF_OUT_DIR: OUT_DIR,
});

async function startPreview() {
    const p = spawn(process.execPath, [VITE_BIN, 'preview', '-c', 'perf/vite.config.mjs'], {
        cwd: clientRoot,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: harnessEnv(),
    });
    p.stderr.on('data', (d) => process.stderr.write(`[vite] ${d}`));
    let exited = false;
    p.on('exit', () => (exited = true));
    const url = `http://localhost:${PORT}/`;
    for (let i = 0; i < 100; i++) {
        // A preview left behind by an earlier run answers on this port too,
        // and would serve ANOTHER brand's bundle: only our own process counts.
        if (exited) {
            throw new Error(`vite preview exited — is something else on port ${PORT}?`);
        }
        try {
            const res = await fetch(url);
            if (res.ok) return { proc: p, url };
        } catch {
            /* not up yet */
        }
        await sleep(100);
    }
    throw new Error('vite preview did not start');
}

// ------------------------------------------------------------ vocabularies

const MIRROR_LABELS = [
    'woodworking project builds', 'nature documentary series', 'late night talk show clips',
    'home cooking recipes', 'guitar lessons for beginners', 'marathon training vlogs',
    'true crime deep dives', 'stand-up comedy specials', 'travel vlogs in japan',
    'pc building guides', 'film essays and reviews', 'korean drama episodes',
    'houseplant care tips', 'chess openings explained', 'sourdough baking',
    'street food tours', 'space and astronomy explainers', 'language learning with natives',
    'indie game playthroughs', 'interior design makeovers', 'cycling tours of the alps',
    'classical piano performances', 'skincare routines', 'history of the roman empire',
    'car restoration projects', 'yoga for flexibility', 'science experiments at home',
    'animated short films', 'personal finance basics', 'birdwatching in the uk',
    'documentaries about the ocean', 'formula 1 race highlights', 'sitcom reruns',
    'math olympiad problems', 'meditation and sleep sounds', 'drone footage of iceland',
    'coffee brewing methods', 'photo editing tutorials', 'basketball game recaps',
    'knitting patterns',
];
const MIRROR_SUBS = [
    'full episodes', 'highlights', 'behind the scenes', 'reactions', 'tutorials',
    'live streams', 'q&a', 'compilations', 'reviews', 'season finales',
];
const MIRROR_PLATFORMS = ['YouTube', 'YouTube', 'YouTube', 'TikTok', 'TikTok', 'Netflix'];

const FILESCAPE_LABELS = [
    'grant proposals', 'quarterly budgets', 'meeting notes', 'conference slides',
    'lab protocols', 'reading lists', 'travel receipts', 'design mockups',
    'user research interviews', 'product roadmaps', 'tax returns', 'lease agreements',
    'recipes', 'family photos', 'thesis drafts', 'lecture recordings', 'code review notes',
    'onboarding guides', 'vendor contracts', 'insurance policies', 'marketing briefs',
    'press releases', 'podcast scripts', 'trip itineraries', 'workout logs', 'garden plans',
    'medical records', 'music sheets', 'book manuscripts', 'board game rules',
    'event invitations', 'job applications', 'course syllabi', 'field notes',
    'warranty cards', 'home renovation plans', 'language flashcards', 'concert tickets',
    'climate data tables', 'archived newsletters',
];
const FILESCAPE_SUBS = [
    '2019', '2020', '2021', '2022', '2023', '2024', 'drafts', 'final', 'shared', 'archive',
];
const FILESCAPE_EXTS = ['pdf', 'md', 'docx', 'xlsx', 'pptx', 'txt', 'jpg', 'pages'];

/**
 * Re-skin the synthetic patents dataset in the brand's vocabulary, by
 * cluster index (labels are not unique strings). Platform keeps the
 * patents and gets a shorter dataset name.
 */
function reskin(ds, brand) {
    const clusters = ds.clusterLabels.filter((l) => l.hierarchy_level === 0).length;
    if (brand === 'platform') {
        ds.dataset.name = 'Wind turbine patents';
        for (const r of ds.rows) {
            r.text =
                `A ${r.cluster_topic} arranged for ${r.title.split(' for ')[1]?.replace(/ #\d+$/, '') ?? 'improved operation'}, ` +
                'comprising a hub-mounted assembly and a controller configured to adjust it in response ' +
                'to measured wind conditions. Filed ' + r.date + '.';
            r.link = `https://patents.example.org/${r.object_id}`;
        }
        return ds;
    }
    const labels = brand === 'mirror' ? MIRROR_LABELS : FILESCAPE_LABELS;
    const subs = brand === 'mirror' ? MIRROR_SUBS : FILESCAPE_SUBS;
    const labelFor = (c) => labels[c % labels.length];
    const subFor = (c, q) => subs[(c + q) % subs.length];
    const t0 = Date.UTC(2004, 0, 1);
    const span = Date.UTC(2024, 0, 1) - t0;
    const newT0 = brand === 'mirror' ? Date.UTC(2019, 2, 1) : Date.UTC(2015, 0, 1);
    const newSpan = (brand === 'mirror' ? Date.UTC(2026, 8, 1) : Date.UTC(2026, 9, 1)) - newT0;
    const redate = (iso) => {
        const f = (Date.parse(iso) - t0) / span;
        return new Date(newT0 + f * newSpan).toISOString().slice(0, 10);
    };

    for (const r of ds.rows) {
        const c = r.cluster;
        const label = labelFor(c);
        r.cluster_topic = label;
        r.kmeans_cluster_topic = label;
        if (r.hdbscan_cluster >= 0) r.hdbscan_cluster_topic = label;
        r.date = redate(r.date);
        if (brand === 'mirror') {
            r.group = MIRROR_PLATFORMS[(r.object_id * 31 + c) % MIRROR_PLATFORMS.length];
            const sub = subFor(c, r.object_id % 4);
            r.title = `${label.charAt(0).toUpperCase()}${label.slice(1)} · ${sub} (${r.object_id % 97})`;
            r.text = `Watched on ${r.group}, ${r.date}. A video about ${label} — ${sub}.`;
            r.link = `https://${r.group.toLowerCase()}.example.org/watch/${r.object_id}`;
        } else {
            r.group = 'files';
            const ext = FILESCAPE_EXTS[(r.object_id * 7 + c) % FILESCAPE_EXTS.length];
            r.title = `${label.replace(/ /g, '-')}-${subFor(c, r.object_id % 4)}-${r.object_id % 89}.${ext}`;
            r.text = `${ext.toUpperCase()} in ~/Documents/${label.replace(/ /g, '-')}/, last modified ${r.date}. One of the ${label}.`;
            r.link = `file:///Users/me/Documents/${label.replace(/ /g, '-')}/${r.title}`;
        }
    }
    for (const oc of ds.bounds.overview_clusters) {
        const label = labelFor(oc.cluster);
        oc.cluster_topic = label;
        oc.kmeans_cluster_topic = label;
        if (oc.hdbscan_cluster >= 0) oc.hdbscan_cluster_topic = label;
    }
    for (const l of ds.clusterLabels) {
        if (l.hierarchy_level === 0) {
            l.label = labelFor(l.cluster_id);
        } else {
            const c = Math.floor(l.cluster_id / 4);
            l.label = `${labelFor(c)} / ${subFor(c, l.cluster_id % 4)}`;
        }
    }
    let k = 0;
    for (const t of ds.topics) {
        if (t.extraction_method === 'top_down') {
            t.text = labelFor(t.ranking);
        } else {
            t.text = `${subFor(k % clusters, Math.floor(k / clusters))}`;
            k += 1;
        }
        t.start = redate(t.start);
        t.end = redate(t.end);
    }
    // Metadata fields in the brand's words (values keep their shape).
    const rename = { assignee: 'channel', filing_year: 'year', cpc_section: 'format' };
    const renameFs = { assignee: 'author', filing_year: 'year', cpc_section: 'file_type' };
    const names = brand === 'mirror' ? rename : renameFs;
    for (const f of ds.metadata) {
        f.name = names[f.name] || f.name;
        if (f.name === 'channel') {
            f.unique_values = f.unique_values.map((v) => v.replace('Assignee', 'Channel'));
            for (const v of f.values) v.value = v.value.replace('Assignee', 'Channel');
        }
        if (f.name === 'author') {
            f.unique_values = f.unique_values.map((v) => v.replace('Assignee', 'Author'));
            for (const v of f.values) v.value = v.value.replace('Assignee', 'Author');
        }
        if (f.name === 'format' || f.name === 'file_type') {
            const vals = f.name === 'format'
                ? ['short', 'episode', 'live', 'clip', 'film', 'series', 'trailer', 'vlog']
                : FILESCAPE_EXTS;
            const old = f.unique_values.slice();
            f.unique_values = vals.slice(0, old.length);
            for (const v of f.values) v.value = vals[old.indexOf(v.value) % vals.length];
        }
        if (f.name === 'year') {
            for (const v of f.values) {
                const row = ds.rows[v.object_id - 1000];
                v.value = row ? Number(row.date.slice(0, 4)) : v.value;
            }
            f.min = newT0 ? new Date(newT0).getUTCFullYear() : f.min;
            f.max = new Date(newT0 + newSpan).getUTCFullYear();
        }
    }
    ds.dataset.name =
        brand === 'mirror' ? 'Algorithmic Mirror: 20260314-amber-lake-q7x2' : 'Documents';
    ds.dataset.slug = brand === 'mirror' ? '20260314-amber-lake-q7x2' : 'documents';
    return ds;
}

// --------------------------------------------------------------- encoding

function findFfmpeg() {
    if (process.env.PERF_FFMPEG) return process.env.PERF_FFMPEG;
    if (spawnSync('which', ['ffmpeg']).status === 0) return 'ffmpeg';
    const root = process.env.PLAYWRIGHT_BROWSERS_PATH;
    if (root && fs.existsSync(root)) {
        for (const d of fs.readdirSync(root)) {
            if (!d.startsWith('ffmpeg')) continue;
            for (const f of fs.readdirSync(path.join(root, d))) {
                if (f.startsWith('ffmpeg')) return path.join(root, d, f);
            }
        }
    }
    return null;
}

// The guide's player should run about this long; a take that came out
// longer (SwiftShader draws a frame per pointer event, so the tour's wall
// clock stretches with the render cost) is sped up to fit.
const TARGET_SECONDS = Number(process.env.PERF_DEMO_SECONDS || 45);

function durationSeconds(ffmpeg, file) {
    const r = spawnSync(ffmpeg, ['-hide_banner', '-i', file], { encoding: 'utf8' });
    const m = /Duration: (\d+):(\d+):(\d+\.?\d*)/.exec(r.stderr || '');
    return m ? Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]) : NaN;
}

function reencode(ffmpeg, src, dest, startSeconds) {
    const probe = spawnSync(ffmpeg, ['-hide_banner', '-encoders'], { encoding: 'utf8' });
    if (!/libvpx-vp9/.test(probe.stdout || '')) {
        console.log('[demo] ffmpeg without libvpx-vp9; keeping the untrimmed VP8 take');
        fs.copyFileSync(src, dest);
        return;
    }
    const total = durationSeconds(ffmpeg, src);
    const tour = Number.isFinite(total) ? total - startSeconds : NaN;
    const speed = Number.isFinite(tour) && tour > TARGET_SECONDS ? tour / TARGET_SECONDS : 1;
    console.log(`[demo] take ${Math.round(tour)} s → ${Math.round(tour / speed)} s (x${speed.toFixed(2)})`);
    const r = spawnSync(
        ffmpeg,
        [
            '-y', '-hide_banner', '-loglevel', 'error',
            '-ss', startSeconds.toFixed(2), '-i', src,
            '-vf', `setpts=PTS/${speed.toFixed(4)}`,
            '-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '36', '-row-mt', '1', '-deadline', 'good',
            '-cpu-used', '2', '-an', '-r', '25', dest,
        ],
        { stdio: 'inherit' }
    );
    if (r.status !== 0) {
        console.log('[demo] re-encode failed; keeping the VP8 take');
        fs.copyFileSync(src, dest);
    }
}

// ------------------------------------------------------------------- tour

async function main() {
    if (!NO_BUILD) {
        console.log(`[demo] building the ${BRAND} harness bundle…`);
        await sh(process.execPath, [VITE_BIN, 'build', '-c', 'perf/vite.config.mjs'], { env: harnessEnv() });
    }
    const { chromium } = require(PLAYWRIGHT);
    const preview = await startPreview();
    console.log(`[demo] generating ${POINTS} synthetic points for ${BRAND}…`);
    const ds = reskin(buildSyntheticDataset({ n: POINTS, clusters: 24 }), BRAND);
    const slug = ds.dataset.slug;
    const mockServer = await startMockApi(ds, PORT + 2);
    const rawDir = fs.mkdtempSync(path.join(os.tmpdir(), `latentlab-demo-${BRAND}-`));

    const browser = await chromium.launch({
        headless: true,
        args: [
            '--use-angle=swiftshader',
            '--enable-unsafe-swiftshader',
            '--ignore-gpu-blocklist',
            '--disable-gpu-vsync',
            '--js-flags=--max-old-space-size=4096',
        ],
    });
    let rawVideo = null;
    let tourStart = 0;
    try {
        const context = await browser.newContext({
            viewport: { width: WIDTH, height: HEIGHT },
            deviceScaleFactor: 1,
            recordVideo: { dir: rawDir, size: { width: WIDTH, height: HEIGHT } },
        });
        const recordingStart = Date.now();
        const page = await context.newPage();
        page.on('pageerror', (e) => console.log('[page error]', e.message));
        page.on('console', (m) => {
            const t = m.text();
            if (m.type() === 'error' && !t.includes('WebSocket') && !t.includes('mock-ws')) {
                console.log('[console error]', t.slice(0, 200));
            }
        });

        await page.goto(`${preview.url}?slug=${slug}`);
        await page.waitForFunction(
            () => window.__perf && (window.__perf.ready || window.__perf.bootError),
            null,
            { timeout: 600000, polling: 200 }
        );
        const bootError = await page.evaluate(() => window.__perf.bootError);
        if (bootError) throw new Error(`harness boot failed: ${bootError}`);
        await page.evaluate(() => window.__perf.stores.loading.getState().setLoadingModalOpen(false));
        // Fonts, labels, contours: let the first frame settle before the poster.
        await sleep(4000);
        fs.mkdirSync(PUBLIC_DIR, { recursive: true });
        await page.screenshot({
            type: 'jpeg',
            quality: 82,
            path: path.join(PUBLIC_DIR, 'demo-poster.jpg'),
        });
        console.log(`[demo] poster written (load took ${Math.round((Date.now() - recordingStart) / 1000)} s)`);
        tourStart = (Date.now() - recordingStart) / 1000;

        const canvas = await page.evaluate(() => {
            const c = document.querySelector('canvas');
            const r = c.getBoundingClientRect();
            return { left: r.left, top: r.top, w: r.width, h: r.height };
        });
        const cx = canvas.left + canvas.w / 2;
        const cy = canvas.top + canvas.h / 2;
        const wheel = async (steps, dir, gap = 90) => {
            await page.mouse.move(cx, cy);
            for (let i = 0; i < steps; i++) {
                await page.mouse.wheel(0, dir * 100);
                await sleep(gap);
            }
        };
        const drag = async (dx, dy, steps = 40, gap = 30) => {
            await page.mouse.move(cx, cy);
            await page.mouse.down();
            for (let i = 1; i <= steps; i++) {
                await page.mouse.move(cx + (dx * i) / steps, cy + (dy * i) / steps);
                await sleep(gap);
            }
            await page.mouse.up();
        };

        const currentZoom = () => page.evaluate(() => window.__perf.deck.getViewports()[0].zoom);
        const zoom0 = await currentZoom();
        const logZoom = async (phase) => console.log(`[demo] zoom after ${phase}: ${(await currentZoom()).toFixed(2)} (opened at ${zoom0.toFixed(2)})`);

        // 1. The overview, then a slow pan across it.
        await sleep(1500);
        await drag(-220, -120);
        await sleep(1200);
        await drag(220, 120);
        await sleep(1000);
        await logZoom('pan');

        // 2. Zoom in on one of the densest clusters (wheel zoom is anchored
        //    on the pointer): its label grows as the finer ones appear. The
        //    page rescales the data before drawing it, so positions come
        //    from the rendered objects (a software pick over the canvas),
        //    not from the synthetic rows.
        const anchorCluster = ds.clusterLabels
            .filter((l) => l.hierarchy_level === 0)
            .sort((a, b) => b.member_count - a.member_count)[2];
        const rendered = await page.evaluate(({ canvas, label }) => {
            const deck = window.__perf.deck;
            const objs = deck
                .pickObjects({ x: 0, y: 0, width: canvas.w, height: canvas.h, layerIds: ['data-layer'] })
                .map((p) => p.object)
                .filter((o) => o && o.cluster_topic === label);
            if (objs.length === 0) return null;
            const cx = objs.reduce((s, o) => s + o.x, 0) / objs.length;
            const cy = objs.reduce((s, o) => s + o.y, 0) / objs.length;
            const nearest = objs
                .map((o) => ({ o, d: (o.x - cx) ** 2 + (o.y - cy) ** 2 }))
                .sort((a, b) => a.d - b.d)[0].o;
            return { cx, cy, nearest: { id: nearest.id, x: nearest.x, y: nearest.y }, count: objs.length };
        }, { canvas, label: anchorCluster.label });
        if (!rendered) throw new Error(`no rendered points for cluster "${anchorCluster.label}"`);
        const toScreen = (pt) =>
            page.evaluate(({ canvas, pt }) => {
                const vp = window.__perf.deck.getViewports()[0];
                const [sx, sy] = vp.project([pt.x, pt.y]);
                return { x: canvas.left + sx, y: canvas.top + sy };
            }, { canvas, pt });
        const anchor = await toScreen({ x: rendered.cx, y: rendered.cy });
        console.log(`[demo] anchor "${anchorCluster.label}" (${rendered.count} points) at ${Math.round(anchor.x)},${Math.round(anchor.y)}`);
        const wheelAt = async (steps, dir, at, gap = 90) => {
            await page.mouse.move(at.x, at.y, { steps: 10 });
            for (let i = 0; i < steps; i++) {
                await page.mouse.wheel(0, dir * 100);
                await sleep(gap);
            }
        };
        await wheelAt(8, -1, anchor);
        await sleep(1800);
        await logZoom('zoom in');

        // 3. Open the cluster's point nearest its centre: the summary panel.
        //    Not through a real click: every pointer event over the canvas
        //    makes headless Chromium pick in software (seconds each at this
        //    zoom), which freezes the screencast and misses Hammer's tap
        //    window anyway. The panel opens the way the click handler would
        //    (GET /object/{id} → store); the pointer is parked over the point
        //    once so the dot's hover highlight marks it.
        const nearest = rendered.nearest;
        const target = await toScreen(nearest);
        await page.mouse.move(target.x, target.y);
        await sleep(600);
        const opened = await page.evaluate(async (id) => {
            const res = await fetch(`/mock-api/object/${id}`);
            const data = await res.json();
            window.__perf.stores.selection.getState().setSidebarObject(data);
            window.__perf.stores.uiPanel.getState().setSelectionPanelOpen(true);
            return data.id;
        }, nearest.id);
        await sleep(4500);
        console.log(`[demo] opened point ${nearest.id}; summary panel object: ${opened}`);
        await page.evaluate(() => {
            window.__perf.stores.uiPanel.getState().setSelectionPanelOpen(false);
            window.__perf.stores.selection.getState().setSidebarObject(undefined);
        });
        await sleep(800);
        await logZoom('summary');

        // 4. Further in, to where titles replace the dots.
        await wheelAt(8, -1, await toScreen({ x: rendered.cx, y: rendered.cy }));
        await sleep(1800);

        // 5. Back out to the whole map — to the zoom the page opened at
        //    (the click's fly-to may have zoomed further in than the wheel did).
        await wheel(12, 1, 70);
        for (let i = 0; i < 40; i++) {
            const z = await currentZoom();
            if (Math.abs(z - zoom0) < 0.25) break;
            await wheel(1, z > zoom0 ? 1 : -1, 70);
        }
        await sleep(1500);
        await logZoom('zoom out');

        // 6. Colour by something else, then as before.
        const colourField = BRAND === 'platform' ? 'cpc_section' : BRAND === 'mirror' ? 'format' : 'file_type';
        await page.evaluate((f) => window.__perf.stores.config.getState().setColorByField(f, 'discrete'), colourField);
        await sleep(2500);
        await page.evaluate(
            (f) => window.__perf.stores.config.getState().setColorByField(f, null),
            BRAND === 'mirror' ? 'group' : 'cluster'
        );
        await sleep(1500);
        await logZoom('colour-by');

        // 7. The timeline: a window sliding across the dataset's dates.
        const range = await page.evaluate(() => window.__perf.stores.timeline.getState().minMaxYears);
        if (range && Number.isFinite(range.min) && Number.isFinite(range.max)) {
            const STEPS = 60;
            const spanMs = range.max - range.min;
            for (let i = 0; i <= STEPS; i++) {
                const hi = range.min + spanMs * (0.15 + (0.85 * i) / STEPS);
                await page.evaluate(
                    (r) => window.__perf.stores.timeline.getState().setTimelineRange(r),
                    { min: range.min, max: hi }
                );
                await sleep(60);
            }
            await sleep(1200);
            await logZoom('timeline scrub');
            await page.evaluate(() => window.__perf.stores.timeline.getState().updateTimelineToFullRange());
        }
        await sleep(1800);
        await logZoom('end');

        rawVideo = page.video();
        await context.close();
    } finally {
        await browser.close();
        preview.proc.kill();
        mockServer.close();
    }

    const rawPath = await rawVideo.path();
    const dest = path.join(PUBLIC_DIR, 'demo.webm');
    const ffmpeg = findFfmpeg();
    if (ffmpeg) {
        console.log(`[demo] re-encoding with ${ffmpeg}`);
        reencode(ffmpeg, rawPath, dest, Math.max(0, tourStart - 0.5));
    } else {
        fs.copyFileSync(rawPath, dest);
    }
    if (!KEEP_RAW) fs.rmSync(rawDir, { recursive: true, force: true });
    const kb = Math.round(fs.statSync(dest).size / 1024);
    console.log(`[demo] wrote ${path.relative(clientRoot, dest)} (${kb} KB) and demo-poster.jpg`);
}

main().catch((e) => {
    console.error(e);
    process.exit(1);
});

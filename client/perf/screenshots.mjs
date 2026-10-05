#!/usr/bin/env node
// Visual-regression screenshots of the map in a fixed set of states, so two
// builds (PERF_OUT_DIR=… node …/vite.js build) can be compared pixel for
// pixel with perf/compare-screenshots.mjs.
//
//   PERF_OUT_DIR=perf/dist-baseline node perf/screenshots.mjs --out perf/shots-baseline
//   node perf/screenshots.mjs --out perf/shots-after
//   node perf/compare-screenshots.mjs perf/shots-baseline perf/shots-after
//
// Rendering is on (software WebGL), so this uses a smaller dataset (5k
// points: titles appear from zoom 4) and waits generously after each state.
import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { buildSyntheticDataset, DEFAULT_SLUG } from './synthetic.mjs';
import { startMockApi } from './mock-api.mjs';

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const clientRoot = path.resolve(here, '..');
const args = process.argv.slice(2);
const argValue = (name, fallback) => {
    const i = args.indexOf(name);
    return i >= 0 && args[i + 1] !== undefined ? args[i + 1] : fallback;
};
const POINTS = Number(argValue('--points', '5000'));
const OUT = path.resolve(clientRoot, argValue('--out', 'perf/shots'));
const SETTLE = Number(argValue('--settle', '3000'));
const PORT = Number(process.env.PERF_PORT || 4173);
// Resolved from node_modules by default; PLAYWRIGHT_PATH points at an install
// elsewhere (e.g. a global one: "$(npm root -g)/playwright").
const PLAYWRIGHT = process.env.PLAYWRIGHT_PATH || 'playwright';
const VITE_BIN = path.join(clientRoot, 'node_modules/.pnpm/node_modules/vite/bin/vite.js');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

fs.mkdirSync(OUT, { recursive: true });
const preview = spawn(process.execPath, [VITE_BIN, 'preview', '-c', 'perf/vite.config.mjs'], {
    cwd: clientRoot,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PERF_PORT: String(PORT) },
});
preview.stderr.on('data', (d) => process.stderr.write(`[vite] ${d}`));
for (let i = 0; i < 100; i++) {
    try {
        if ((await fetch(`http://localhost:${PORT}/`)).ok) break;
    } catch {}
    await sleep(100);
}
const { chromium } = require(PLAYWRIGHT);
const ds = buildSyntheticDataset({ n: POINTS, slug: DEFAULT_SLUG });
const mockServer = await startMockApi(ds, PORT + 2);
const browser = await chromium.launch({
    headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 });
page.on('pageerror', (e) => console.log('[pageerror]', e.message));
await page.goto(`http://localhost:${PORT}/?slug=${DEFAULT_SLUG}`);
await page.waitForFunction(() => window.__perf && (window.__perf.ready || window.__perf.bootError), null, {
    timeout: 300000,
    polling: 200,
});
await page.evaluate(() => window.__perf.stores.loading.getState().setLoadingModalOpen(false));
// Park the pointer off-canvas so no hover state leaks into the shots.
await page.mouse.move(5, 5);
await sleep(SETTLE);

const canvas = await page.evaluate(() => {
    const r = document.querySelector('canvas').getBoundingClientRect();
    return { left: r.left, top: r.top, w: r.width, h: r.height };
});
const cx = canvas.left + canvas.w / 2;
const cy = canvas.top + canvas.h / 2;
const clip = { x: canvas.left, y: canvas.top, width: canvas.w, height: canvas.h };

async function shot(name) {
    await sleep(SETTLE);
    const file = path.join(OUT, `${name}.png`);
    await page.screenshot({ path: file, clip });
    const zoom = await page.evaluate(() => window.__perf.deck.getViewports()[0].zoom.toFixed(3));
    console.log(`[shot] ${name} (zoom ${zoom})`);
}
const wheel = async (ticks, dir, x = cx, y = cy) => {
    await page.mouse.move(x, y);
    for (let i = 0; i < ticks; i++) {
        await page.mouse.wheel(0, dir * -100);
        await sleep(150);
    }
    await page.mouse.move(5, 5);
};
// 1. Overview, cluster colouring.
await shot('01-overview');
// 2. Zoomed to sub-cluster level (HDBSCAN hierarchy shading by zoom).
await wheel(4, 1);
await shot('02-zoom-subclusters');
// 3. Timeline window (GPU filter on dots, worker contours).
await page.evaluate(() => {
    const s = window.__perf.stores.timeline.getState();
    const r = s.minMaxYears;
    s.setTimelineRange({ min: r.min + (r.max - r.min) * 0.3, max: r.min + (r.max - r.min) * 0.8 });
});
await shot('03-timeline-window');
await page.evaluate(() => window.__perf.stores.timeline.getState().updateTimelineToFullRange());
// 4. Colour by a metadata field.
await page.evaluate(() => window.__perf.stores.config.getState().setColorByField('assignee', 'discrete'));
await shot('04-colorby-assignee');
await page.evaluate(() => window.__perf.stores.config.getState().setColorByField('cluster', null));
// 5. Keyword highlight (grey-out).
await page.evaluate(() => {
    const ids = window.__perf.stores.data.getState().dataPoints.slice(0, 400).map((d) => d.object_id);
    window.__perf.stores.searchQA.getState().setKeywordMatchIds(ids);
});
await shot('05-keyword-highlight');
await page.evaluate(() => window.__perf.stores.searchQA.getState().setKeywordMatchIds(null));
// 6. Topic selection (only selected members visible).
await page.evaluate(() => {
    const ids = window.__perf.stores.data.getState().dataPoints.filter((d) => d.hdbscan_cluster === 3).map((d) => d.object_id);
    window.__perf.stores.selection.getState().setSelectedObjectIds(new Set(ids));
});
await shot('06-topic-selection');
await page.evaluate(() => window.__perf.stores.selection.getState().setSelectedObjectIds(new Set()));
// 7. Legend category hidden (cluster-topic key, as the legend click sends).
await page.evaluate(() => {
    const row = window.__perf.stores.data.getState().dataPoints.find((d) => d.hdbscan_cluster === 5);
    window.__perf.stores.selection.getState().setSelectedGroups(new Set([row.hdbscan_cluster_topic]));
});
await shot('07-legend-hidden-cluster5');
await page.evaluate(() => window.__perf.stores.selection.getState().setSelectedGroups(new Set()));
// 8. Metadata filter (grey-out of non-matching points).
await page.evaluate(() => {
    const ids = window.__perf.stores.data.getState().dataPoints.filter((d) => d.object_id % 3 === 0).map((d) => d.object_id);
    window.__perf.stores.metadataFilters.getState().setFilteredObjectIds(new Set(ids));
});
await shot('08-metadata-filter');
await page.evaluate(() => window.__perf.stores.metadataFilters.getState().setFilteredObjectIds(null));
// 9. Click a point: fly-to + sidebar outline.
const target = await page.evaluate(({ canvas }) => {
    const deck = window.__perf.deck;
    const info = deck.pickObject({ x: canvas.w / 2, y: canvas.h / 2, radius: 300, layerIds: ['data-layer'] });
    if (!info || !info.object) return null;
    const [sx, sy] = deck.getViewports()[0].project([info.object.x, info.object.y]);
    return { x: canvas.left + sx, y: canvas.top + sy, id: info.object.id };
}, { canvas });
if (target) {
    await page.mouse.click(target.x, target.y);
    await page.mouse.move(5, 5);
    await sleep(1500);
    const selected = await page.evaluate(() => window.__perf.stores.selection.getState().sidebarObject?.id);
    console.log(`[shot] clicked ${target.id} → sidebar ${selected}`);
}
await shot('09-after-click');
// 10. Deep zoom into the title band (culled previews + collision filter).
await wheel(5, 1);
await shot('10-titles-band');
// 11. Pan at the title band.
await page.mouse.move(cx, cy);
await page.mouse.down();
for (let i = 1; i <= 10; i++) {
    await page.mouse.move(cx + i * 20, cy + i * 8);
    await sleep(100);
}
await page.mouse.up();
await page.mouse.move(5, 5);
await shot('11-titles-panned');
// 12. Back out to overview.
await wheel(9, -1);
await shot('12-zoomed-out');
// 13. Snap to grid at the overview.
await page.evaluate(() => window.__perf.stores.config.getState().setSnapToGrid(true));
await shot('13-snap-to-grid');
await page.evaluate(() => window.__perf.stores.config.getState().setSnapToGrid(false));

await browser.close();
preview.kill();
mockServer.close();
console.log(`[shot] written to ${path.relative(clientRoot, OUT)}`);

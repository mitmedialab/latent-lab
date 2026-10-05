#!/usr/bin/env node
// Diagnose which deck.gl attributes get invalidated by one interaction.
//   node perf/diagnose.mjs [--points 20000] [--action wheel|scrub|colorby]
import { createRequire } from 'node:module';
import path from 'node:path';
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
const POINTS = Number(argValue('--points', '20000'));
const ACTION = argValue('--action', 'wheel');
const PORT = Number(process.env.PERF_PORT || 4173);
// Resolved from node_modules by default; PLAYWRIGHT_PATH points at an install
// elsewhere (e.g. a global one: "$(npm root -g)/playwright").
const PLAYWRIGHT = process.env.PLAYWRIGHT_PATH || 'playwright';
const VITE_BIN = path.join(clientRoot, 'node_modules/.pnpm/node_modules/vite/bin/vite.js');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const preview = spawn(process.execPath, [VITE_BIN, 'preview', '-c', 'perf/vite.config.mjs'], {
    cwd: clientRoot,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PERF_PORT: String(PORT) },
});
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
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('[pageerror]', e.message));
page.on('console', (m) => {
    if (m.text().startsWith('[diag]')) console.log(m.text());
});
await page.goto(`http://localhost:${PORT}/?slug=${DEFAULT_SLUG}&nodraw=1`);
await page.waitForFunction(() => window.__perf && (window.__perf.ready || window.__perf.bootError), null, {
    timeout: 300000,
    polling: 200,
});
await sleep(3000);
await page.evaluate(() => window.__perf.stores.loading.getState().setLoadingModalOpen(false));
await sleep(500);

// Install hooks on the prototypes reachable from live layer instances.
await page.evaluate(() => {
    const deck = window.__perf.deck;
    const layers = deck.layerManager.getLayers();
    const log = (window.__diag = []);
    const seenProtos = new Set();
    for (const layer of layers) {
        const am = layer.getAttributeManager && layer.getAttributeManager();
        if (!am) continue;
        const amProto = Object.getPrototypeOf(am);
        if (!seenProtos.has(amProto)) {
            seenProtos.add(amProto);
            const origInvalidate = amProto.invalidate;
            amProto.invalidate = function (name, dataRange) {
                log.push({ kind: 'invalidate', attr: name, stack: new Error().stack.split('\n').slice(2, 7).join(' <- ') });
                return origInvalidate.call(this, name, dataRange);
            };
            const origInvalidateAll = amProto.invalidateAll;
            amProto.invalidateAll = function (dataRange) {
                log.push({ kind: 'invalidateAll', stack: new Error().stack.split('\n').slice(2, 7).join(' <- ') });
                return origInvalidateAll.call(this, dataRange);
            };
            const origUpdate = amProto._updateAttribute;
            amProto._updateAttribute = function (opts) {
                const t = performance.now();
                const r = origUpdate.call(this, opts);
                log.push({ kind: 'updateAttribute', attr: opts.attribute.id, n: opts.numInstances, ms: Math.round(performance.now() - t) });
                return r;
            };
        }
    }
    // TextLayer internals
    const text = layers.find((l) => l.id === 'previews-layer');
    if (text) {
        const proto = Object.getPrototypeOf(text);
        for (const m of ['_updateText', '_updateFontAtlas']) {
            const orig = proto[m];
            proto[m] = function (...a) {
                const t = performance.now();
                const r = orig.apply(this, a);
                log.push({ kind: m, layer: this.id, result: r, ms: Math.round(performance.now() - t) });
                return r;
            };
        }
        const origSetState = proto.setState;
        proto.setState = function (s) {
            if (s && 'styleVersion' in s) log.push({ kind: 'styleVersion', layer: this.id, v: s.styleVersion });
            return origSetState.call(this, s);
        };
    }
    // Layer-level diff reasons for every top-level layer
    for (const layer of layers) {
        const proto = Object.getPrototypeOf(layer);
        if (proto.__diagWrapped) continue;
        proto.__diagWrapped = true;
        const orig = proto._diffProps;
        proto._diffProps = function (newProps, oldProps) {
            const r = orig.call(this, newProps, oldProps);
            const f = this.internalState && this.internalState.changeFlags;
            if (f && (f.dataChanged || f.propsChanged || f.updateTriggersChanged || f.extensionsChanged)) {
                log.push({
                    kind: 'diff',
                    layer: this.id,
                    dataChanged: f.dataChanged,
                    propsChanged: f.propsChanged,
                    updateTriggersChanged: f.updateTriggersChanged ? Object.keys(f.updateTriggersChanged).join(',') : false,
                    extensionsChanged: f.extensionsChanged,
                });
            }
            return r;
        };
    }
});

const canvas = await page.evaluate(() => {
    const r = document.querySelector('canvas').getBoundingClientRect();
    return { left: r.left, top: r.top, w: r.width, h: r.height };
});
const cx = canvas.left + canvas.w / 2;
const cy = canvas.top + canvas.h / 2;
await page.evaluate(() => (window.__diag.length = 0));
if (ACTION === 'wheel') {
    await page.mouse.move(cx, cy);
    await page.mouse.wheel(0, -100);
} else if (ACTION === 'scrub') {
    await page.evaluate(() => {
        const s = window.__perf.stores.timeline.getState();
        const r = s.minMaxYears;
        s.setTimelineRange({ min: r.min, max: r.min + (r.max - r.min) * 0.8 });
    });
} else if (ACTION === 'colorby') {
    await page.evaluate(() => window.__perf.stores.config.getState().setColorByField('assignee', 'discrete'));
} else if (ACTION === 'click') {
    const target = await page.evaluate(({ canvas }) => {
        const deck = window.__perf.deck;
        const info = deck.pickObject({ x: canvas.w / 2, y: canvas.h / 2, radius: 300, layerIds: ['data-layer'] });
        if (!info || !info.object) return null;
        const [sx, sy] = deck.getViewports()[0].project([info.object.x, info.object.y]);
        const again = deck.pickObject({ x: sx, y: sy, radius: 0 });
        return { sx, sy, id: info.object.id, againId: again && again.object ? again.object.id : null, againLayer: again && again.layer ? again.layer.id : null, cursorSelected: window.__perf.stores.tools.getState().cursorSelected };
    }, { canvas });
    console.log('[diag] target', JSON.stringify(target));
    if (target) {
        await page.mouse.click(canvas.left + target.sx, canvas.top + target.sy);
        for (let i = 0; i < 6; i++) {
            await sleep(500);
            const st = await page.evaluate(() => ({
                sidebar: window.__perf.stores.selection.getState().sidebarObject?.id ?? null,
                zoom: window.__perf.deck.getViewports()[0].zoom,
                vizRenders: window.__perf.setPropsCount,
            }));
            console.log('[diag] after click', JSON.stringify(st));
        }
    }
}
const readFilter = () =>
    page.evaluate(() => {
        const deck = window.__perf.deck;
        const layer = deck.layerManager.getLayers().find((l) => l.id === 'data-layer');
        return {
            layerMax: layer?.props.filterRange?.[1],
            storeMax: window.__perf.stores.timeline.getState().timelineRange?.max,
            vizRenders: window.__perf.setPropsCount,
        };
    });
if (ACTION === 'scrub') {
    await sleep(50);
    console.log('[diag] +50ms', JSON.stringify(await readFilter()));
}
await sleep(2500);
if (ACTION === 'scrub') console.log('[diag] +2.5s', JSON.stringify(await readFilter()));
const diag = await page.evaluate(() => window.__diag);
for (const d of diag) console.log(JSON.stringify(d));
await browser.close();
preview.kill();
mockServer.close();

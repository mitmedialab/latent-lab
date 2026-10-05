#!/usr/bin/env node
// Opens the harness page, streams every console line, and prints the load
// state once a second — for debugging the harness itself.
//   node perf/debug.mjs [--points 20000] [--seconds 90]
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
const SECONDS = Number(argValue('--seconds', '90'));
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
preview.stderr.on('data', (d) => process.stderr.write(`[vite] ${d}`));
for (let i = 0; i < 100; i++) {
    try {
        if ((await fetch(`http://localhost:${PORT}/`)).ok) break;
    } catch {}
    await sleep(100);
}

const { chromium } = require(PLAYWRIGHT);
const ds = buildSyntheticDataset({ n: POINTS, slug: DEFAULT_SLUG });
const slug = ds.dataset.slug;
const mockServer = await startMockApi(ds, PORT + 2, { log: (...a) => console.log('[mock]', ...a) });
const browser = await chromium.launch({
    headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('[pageerror]', e.message));
page.on('console', (m) => console.log(`[${m.type()}]`, m.text().slice(0, 400)));
page.on('requestfailed', (r) => console.log('[requestfailed]', r.url(), r.failure()?.errorText));
const t0 = Date.now();
await page.goto(`http://localhost:${PORT}/?slug=${slug}`);
for (let i = 0; i < SECONDS; i++) {
    await sleep(1000);
    const state = await page.evaluate(() => {
        const p = window.__perf;
        if (!p) return 'no __perf';
        const data = p.stores.data.getState();
        const loading = p.stores.loading.getState();
        return {
            ready: p.ready,
            bootError: p.bootError,
            points: data.dataPoints.length,
            vizLoaded: loading.visualizationLoaded,
            modal: loading.loadingModalOpen,
            deck: !!p.deck,
            layers: p.deck ? p.deck.layerManager.getLayers().map((l) => `${l.id}${l.props.visible ? '' : '(hidden)'}`).join(',') : '',
            commits: p.commits.length,
            setProps: p.setPropsCount,
        };
    }).catch((e) => String(e));
    console.log(`[state +${Math.round((Date.now() - t0) / 1000)}s]`, JSON.stringify(state));
    if (state && state.ready) break;
}
await browser.close();
preview.kill();
mockServer.close();

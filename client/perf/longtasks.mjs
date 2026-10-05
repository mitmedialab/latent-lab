#!/usr/bin/env node
// Loads the harness page and reports every main-thread long task (>50 ms)
// the page incurs while the point stream runs, next to the loader's own
// `[load]` console lines — for finding the one task that makes Chrome show
// "Page Unresponsive" mid-load.
//   node perf/longtasks.mjs [--points 120000] [--seconds 240] [--draw]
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
const POINTS = Number(argValue('--points', '120000'));
const SECONDS = Number(argValue('--seconds', '240'));
const DRAW = args.includes('--draw');
// --profile: record a CPU profile for the whole load and print the top
// functions by self / inclusive time (same summariser as run.mjs).
const PROFILE = args.includes('--profile');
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
const mockServer = await startMockApi(ds, PORT + 2);
const browser = await chromium.launch({
    headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--js-flags=--max-old-space-size=4096'],
});
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
await page.addInitScript(() => {
    window.__longTasks = [];
    try {
        new PerformanceObserver((list) => {
            for (const e of list.getEntries()) {
                window.__longTasks.push({ start: Math.round(e.startTime), dur: Math.round(e.duration) });
            }
        }).observe({ entryTypes: ['longtask'] });
    } catch {}
});
page.on('pageerror', (e) => console.log('[pageerror]', e.message));
page.on('console', (m) => {
    const t = m.text();
    if (t.startsWith('[load]') || m.type() === 'error') console.log(`[${m.type()}]`, t.slice(0, 300));
});
const cdp = await page.context().newCDPSession(page);
if (PROFILE) {
    await cdp.send('Profiler.enable');
    await cdp.send('Profiler.setSamplingInterval', { interval: 500 });
    await cdp.send('Profiler.start');
}
const t0 = Date.now();
await page.goto(`http://localhost:${PORT}/?slug=${slug}${DRAW ? '' : '&nodraw=1'}`);
let seen = 0;
for (let i = 0; i < SECONDS; i++) {
    await sleep(1000);
    const tick = Date.now();
    const state = await page.evaluate(() => {
        const p = window.__perf;
        const data = p?.stores?.data?.getState();
        return {
            ready: !!p?.ready,
            bootError: p?.bootError ?? null,
            points: data ? data.dataPoints.length : -1,
            tasks: window.__longTasks,
        };
    }).catch((e) => ({ error: String(e) }));
    const blocked = Date.now() - tick;
    if (state.error) {
        console.log(`[+${Math.round((tick - t0) / 1000)}s] evaluate failed: ${state.error}`);
        continue;
    }
    const fresh = state.tasks.slice(seen);
    seen = state.tasks.length;
    const big = fresh.filter((t) => t.dur >= 200);
    console.log(
        `[+${Math.round((tick - t0) / 1000)}s] points=${state.points} longTasks=${fresh.length} ` +
            `(>=200ms: ${big.map((t) => `${t.dur}ms@${t.start}`).join(' ') || 'none'})` +
            (blocked > 1500 ? ` evaluate waited ${blocked}ms (main thread blocked)` : '')
    );
    if (state.bootError) {
        console.log('[bootError]', state.bootError);
        break;
    }
    if (state.ready) break;
}
const stats = await (await fetch(`http://localhost:${PORT + 2}/__stats`)).json().catch(() => null);
console.log(`\nmock-api stats: ${JSON.stringify(stats)}`);
const all = await page.evaluate(() => window.__longTasks);
const worst = [...all].sort((a, b) => b.dur - a.dur).slice(0, 8);
console.log(`\nlong tasks total=${all.length} sum=${all.reduce((s, t) => s + t.dur, 0)}ms worst: ${worst.map((t) => `${t.dur}ms@${t.start}`).join(' ')}`);
if (PROFILE) {
    const { profile } = await cdp.send('Profiler.stop');
    const { summarizeProfile } = await import('./profile-summary.mjs');
    const sum = summarizeProfile(profile, 25);
    console.log(`\nCPU profile: ${sum.totalMs}ms sampled`);
    console.log('top self:');
    for (const r of sum.self) console.log(`  ${String(r.ms).padStart(8)}ms  ${r.fn}`);
    console.log('top inclusive:');
    for (const r of sum.inclusive) console.log(`  ${String(r.ms).padStart(8)}ms  ${r.fn}`);
}
await browser.close();
preview.kill();
mockServer.close();

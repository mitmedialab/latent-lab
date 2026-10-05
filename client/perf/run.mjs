#!/usr/bin/env node
// Map performance harness driver.
//
//   node perf/run.mjs [--label before] [--points 120000] [--no-build] [--repeat 1] [--draw]
//
// Builds the harness bundle (perf/vite.config.mjs), serves it with vite
// preview, launches headless Chromium (software WebGL), serves a synthetic
// dataset through Playwright request routing as the mock API, then drives
// pan / wheel-zoom / hover / click / color-by / timeline interactions while
// recording per-scenario main-thread time (CDP Performance metrics), React
// commits (<Profiler>), <Visualization> render counts and a CPU profile.
//
// GPU time is NOT measured here (SwiftShader software rendering); the
// numbers isolate main-thread JS cost, which is what the fixes target.
// Caveat: a software pick at 120k points takes >1 s, which breaks Hammer's
// 250 ms tap window, so the click scenario measures the two picks only — use
// `diagnose.mjs --action click --points 20000` to see the fly-to + sidebar.
import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { buildSyntheticDataset, DEFAULT_SLUG } from './synthetic.mjs';
import { startMockApi } from './mock-api.mjs';
import { summarizeProfile } from './profile-summary.mjs';

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const clientRoot = path.resolve(here, '..');

const args = process.argv.slice(2);
const argValue = (name, fallback) => {
    const i = args.indexOf(name);
    return i >= 0 && args[i + 1] !== undefined ? args[i + 1] : fallback;
};
const LABEL = argValue('--label', 'run');
const POINTS = Number(argValue('--points', '120000'));
const REPEAT = Number(argValue('--repeat', '1'));
const NO_BUILD = args.includes('--no-build');
// Default: skip the main GPU draw pass (see harness/main.tsx). --draw keeps it.
const DRAW = args.includes('--draw');
const PORT = Number(process.env.PERF_PORT || 4173);
// Resolved from node_modules by default; PLAYWRIGHT_PATH points at an install
// elsewhere (e.g. a global one: "$(npm root -g)/playwright").
const PLAYWRIGHT = process.env.PLAYWRIGHT_PATH || 'playwright';
const VITE_BIN = path.join(clientRoot, 'node_modules/.pnpm/node_modules/vite/bin/vite.js');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function sh(cmd, cmdArgs, opts = {}) {
    return new Promise((resolve, reject) => {
        const p = spawn(cmd, cmdArgs, { stdio: 'inherit', cwd: clientRoot, ...opts });
        p.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`${cmd} exited ${code}`))));
    });
}

async function startPreview() {
    const p = spawn(process.execPath, [VITE_BIN, 'preview', '-c', 'perf/vite.config.mjs'], {
        cwd: clientRoot,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: { ...process.env, PERF_PORT: String(PORT) },
    });
    p.stderr.on('data', (d) => process.stderr.write(`[vite] ${d}`));
    // Wait for the port.
    const url = `http://localhost:${PORT}/`;
    for (let i = 0; i < 100; i++) {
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

// ------------------------------------------------------------- CPU profile

// ------------------------------------------------------------------ driver
async function main() {
    if (!NO_BUILD) {
        console.log('[perf] building harness bundle…');
        await sh(process.execPath, [VITE_BIN, 'build', '-c', 'perf/vite.config.mjs'], {
            env: { ...process.env, PERF_PORT: String(PORT) },
        });
    }
    const { chromium } = require(PLAYWRIGHT);
    const preview = await startPreview();
    console.log(`[perf] generating ${POINTS} synthetic points…`);
    const ds = buildSyntheticDataset({ n: POINTS, slug: DEFAULT_SLUG });
    const mockServer = await startMockApi(ds, PORT + 2);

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
    const results = [];
    try {
        for (let rep = 0; rep < REPEAT; rep++) {
            const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
            page.on('pageerror', (e) => console.log('[page error]', e.message));
            page.on('console', (m) => {
                const t = m.text();
                if (m.type() === 'error' && !t.includes('WebSocket') && !t.includes('mock-ws')) {
                    console.log('[console error]', t.slice(0, 300));
                }
                if (t.startsWith('[perf harness]')) console.log(t);
            });
            const cdp = await page.context().newCDPSession(page);
            await cdp.send('Performance.enable');
            await cdp.send('Profiler.enable');
            await cdp.send('Profiler.setSamplingInterval', { interval: 500 });

            const metrics = async () => {
                const { metrics } = await cdp.send('Performance.getMetrics');
                const m = Object.fromEntries(metrics.map((x) => [x.name, x.value]));
                return {
                    task: m.TaskDuration * 1000,
                    script: m.ScriptDuration * 1000,
                    layout: m.LayoutDuration * 1000,
                    style: m.RecalcStyleDuration * 1000,
                    heapMB: m.JSHeapUsedSize / 1048576,
                };
            };
            const diff = (a, b) => ({
                task: Math.round(b.task - a.task),
                script: Math.round(b.script - a.script),
                layout: Math.round(b.layout - a.layout),
                style: Math.round(b.style - a.style),
            });
            const resetCounters = (label) =>
                page.evaluate((l) => {
                    window.__perf.label = l;
                    window.__perf.commits.length = 0;
                    window.__perf.setPropsCount = 0;
                }, label);
            const readCounters = () =>
                page.evaluate(() => ({
                    commits: window.__perf.commits.length,
                    commitMs: Math.round(
                        window.__perf.commits.reduce((s, c) => s + c.actualDuration, 0)
                    ),
                    vizRenders: window.__perf.setPropsCount,
                }));

            // ---- load
            const tLoad0 = Date.now();
            const m0 = await metrics();
            await resetCounters('load').catch(() => {});
            await page.goto(`${preview.url}?slug=${DEFAULT_SLUG}${DRAW ? '' : '&nodraw=1'}`);
            await page.waitForFunction(() => window.__perf && (window.__perf.ready || window.__perf.bootError), null, {
                timeout: 600000,
                polling: 200,
            });
            const bootError = await page.evaluate(() => window.__perf.bootError);
            if (bootError) throw new Error(`harness boot failed: ${bootError}`);
            // Let the post-load debounces (dataInView, contours, lapjv) settle.
            await sleep(3000);
            const m1 = await metrics();
            const loadCounters = await readCounters();
            results.push({
                rep,
                name: 'load (stream + first render + settle)',
                wallMs: Date.now() - tLoad0,
                during: diff(m0, m1),
                trailing: { task: 0, script: 0, layout: 0, style: 0 },
                ...loadCounters,
                events: 1,
                heapMB: Math.round(m1.heapMB),
            });
            // Close the loading modal if it is still up, so pointer events reach the canvas.
            await page.evaluate(() => window.__perf.stores.loading.getState().setLoadingModalOpen(false));
            await sleep(500);

            const canvas = await page.evaluate(() => {
                const c = document.querySelector('canvas');
                const r = c.getBoundingClientRect();
                return { left: r.left, top: r.top, w: r.width, h: r.height };
            });
            const cx = canvas.left + canvas.w / 2;
            const cy = canvas.top + canvas.h / 2;

            const measure = async (name, fn, { settleMs = 1500, events = 1 } = {}) => {
                await resetCounters(name);
                const a = await metrics();
                await cdp.send('Profiler.start');
                const t0 = Date.now();
                const extra = (await fn()) || {};
                const wallMs = Date.now() - t0;
                const b = await metrics();
                await sleep(settleMs);
                const c = await metrics();
                const { profile } = await cdp.send('Profiler.stop');
                const counters = await readCounters();
                const r = {
                    rep,
                    name,
                    wallMs,
                    during: diff(a, b),
                    trailing: diff(b, c),
                    ...counters,
                    events,
                    heapMB: Math.round(c.heapMB),
                    profile: summarizeProfile(profile),
                    ...extra,
                };
                results.push(r);
                console.log(
                    `[perf] ${name.padEnd(28)} wall ${String(wallMs).padStart(5)}ms  ` +
                        `task ${String(r.during.task).padStart(5)}ms (+${r.trailing.task} trailing)  ` +
                        `commits ${counters.commits}  vizRenders ${counters.vizRenders}`
                );
                return r;
            };

            // ---- idle
            await measure('idle 2s', async () => sleep(2000), { settleMs: 0 });

            // ---- pan at overview zoom
            const PAN_STEPS = 40;
            await measure(
                'pan (40 pointermoves)',
                async () => {
                    await page.mouse.move(cx, cy);
                    await page.mouse.down();
                    for (let i = 1; i <= PAN_STEPS; i++) {
                        await page.mouse.move(cx + i * 5, cy + i * 3);
                        await sleep(16);
                    }
                    await page.mouse.up();
                },
                { events: PAN_STEPS }
            );

            // ---- wheel zoom in (shallow) and back out
            const WHEEL = 12;
            await measure(
                'wheel zoom in x12 (to ~z6)',
                async () => {
                    await page.mouse.move(cx, cy);
                    for (let i = 0; i < WHEEL; i++) {
                        await page.mouse.wheel(0, -100);
                        await sleep(16);
                    }
                },
                { events: WHEEL }
            );
            await measure(
                'wheel zoom out x12',
                async () => {
                    for (let i = 0; i < WHEEL; i++) {
                        await page.mouse.wheel(0, 100);
                        await sleep(16);
                    }
                },
                { events: WHEEL }
            );

            // ---- hover sweep (deterministic: one pick + callback per step,
            // exactly what deck does once per animation frame while the
            // pointer moves). Pick GPU readback is software here.
            const HOVER = 40;
            await measure(
                'hover sweep (40 picks)',
                async () => {
                    const pickMs = await page.evaluate(
                        async ({ n, canvas }) => {
                            const deck = window.__perf.deck;
                            let pickTotal = 0;
                            let hits = 0;
                            for (let i = 0; i < n; i++) {
                                const x = canvas.w * 0.25 + (canvas.w * 0.5 * i) / (n - 1);
                                const y = canvas.h * 0.5 + Math.sin(i) * 20;
                                deck._onPointerMove({
                                    type: 'pointermove',
                                    offsetCenter: { x, y },
                                    leftButton: false,
                                    rightButton: false,
                                    srcEvent: {},
                                });
                                const t = performance.now();
                                deck._pickAndCallback();
                                pickTotal += performance.now() - t;
                                if (deck.cursorState.isHovering) hits += 1;
                                await new Promise((r) => setTimeout(r, 16));
                            }
                            return { pickMs: Math.round(pickTotal), hits };
                        },
                        { n: HOVER, canvas }
                    );
                    return { pickMs: pickMs.pickMs, hoverHits: pickMs.hits };
                },
                { events: HOVER }
            );

            // ---- click a point (fly-to transition + /object fetch + sidebar)
            // Pick the point nearest the centre, then project ITS position to
            // screen space (info.pixel is the pick request position, not the
            // object's) so the click lands on the dot.
            const target = await page.evaluate(
                ({ canvas }) => {
                    const deck = window.__perf.deck;
                    const info = deck.pickObject({
                        x: canvas.w / 2,
                        y: canvas.h / 2,
                        radius: 300,
                        layerIds: ['data-layer'],
                    });
                    if (!info || !info.object) return null;
                    const vp = deck.getViewports()[0];
                    const [sx, sy] = vp.project([info.object.x, info.object.y]);
                    return { x: canvas.left + sx, y: canvas.top + sy, id: info.object.id };
                },
                { canvas }
            );
            if (target) {
                await measure(
                    'click point (fly-to 1s)',
                    async () => {
                        await page.mouse.click(target.x, target.y);
                        await sleep(1300);
                        const selected = await page.evaluate(
                            () => window.__perf.stores.selection.getState().sidebarObject?.id
                        );
                        return { clickedId: target.id, selectedId: selected ?? null };
                    },
                    { settleMs: 1200 }
                );
            } else {
                console.log('[perf] no point near centre to click');
            }

            // ---- color-by toggles
            await measure(
                'color-by → metadata (assignee)',
                async () => {
                    await page.evaluate(() =>
                        window.__perf.stores.config.getState().setColorByField('assignee', 'discrete')
                    );
                    await sleep(1200);
                },
                { settleMs: 1500 }
            );
            await measure(
                'color-by → cluster',
                async () => {
                    await page.evaluate(() =>
                        window.__perf.stores.config.getState().setColorByField('cluster', null)
                    );
                    await sleep(1200);
                },
                { settleMs: 1500 }
            );

            // ---- timeline scrub
            const SCRUB = 30;
            await measure(
                'timeline scrub (30 steps)',
                async () => {
                    const range = await page.evaluate(() => window.__perf.stores.timeline.getState().minMaxYears);
                    for (let i = 1; i <= SCRUB; i++) {
                        await page.evaluate(
                            (r) => window.__perf.stores.timeline.getState().setTimelineRange(r),
                            { min: range.min, max: range.min + (range.max - range.min) * (0.3 + (0.7 * i) / SCRUB) }
                        );
                        await sleep(33);
                    }
                    // Is the dot layer's GPU filter range following the store?
                    // Read right after the last tick and again after the
                    // worker/tessellation work has landed.
                    const readLag = () =>
                        page.evaluate(() => {
                            const deck = window.__perf.deck;
                            const layer = deck.layerManager.getLayers().find((l) => l.id === 'data-layer');
                            const store = window.__perf.stores.timeline.getState().timelineRange;
                            return layer?.props.filterRange?.[1] === store?.max;
                        });
                    const dotFilterInSyncImmediately = await readLag();
                    await sleep(500);
                    const dotFilterInSyncAfter500ms = await readLag();
                    return { dotFilterInSyncImmediately, dotFilterInSyncAfter500ms };
                },
                { events: SCRUB, settleMs: 1500 }
            );
            await page.evaluate(() => window.__perf.stores.timeline.getState().updateTimelineToFullRange());
            await sleep(1500);

            // ---- deep zoom (titles band at ≥ previewCutOff=16 for 100k), pan there, zoom out
            const DEEP = 36;
            await measure(
                'wheel zoom in x36 (to ~z20, titles)',
                async () => {
                    await page.mouse.move(cx, cy);
                    for (let i = 0; i < DEEP; i++) {
                        await page.mouse.wheel(0, -100);
                        await sleep(16);
                    }
                    return { zoom: await page.evaluate(() => window.__perf.deck.getViewports()[0].zoom) };
                },
                { events: DEEP }
            );
            await measure(
                'pan at deep zoom (40 moves)',
                async () => {
                    await page.mouse.move(cx, cy);
                    await page.mouse.down();
                    for (let i = 1; i <= PAN_STEPS; i++) {
                        await page.mouse.move(cx + i * 5, cy + i * 3);
                        await sleep(16);
                    }
                    await page.mouse.up();
                },
                { events: PAN_STEPS }
            );
            await measure(
                'wheel zoom out x36',
                async () => {
                    for (let i = 0; i < DEEP; i++) {
                        await page.mouse.wheel(0, 100);
                        await sleep(16);
                    }
                },
                { events: DEEP }
            );

            await page.close();
        }
    } finally {
        await browser.close();
        preview.proc.kill();
        mockServer.close();
    }

    // ---- report
    const outDir = path.join(here, 'results');
    fs.mkdirSync(outDir, { recursive: true });
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const outFile = path.join(outDir, `${LABEL}-${POINTS}-${stamp}.json`);
    fs.writeFileSync(outFile, JSON.stringify({ label: LABEL, points: POINTS, results }, null, 2));

    console.log(`\n## ${LABEL} — ${POINTS.toLocaleString()} points (main-thread ms; GPU excluded)\n`);
    console.log('| scenario | events | wall ms | task ms | script ms | layout+style ms | trailing task ms | React commits | commit ms | Visualization renders | ms/event |');
    console.log('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|');
    for (const r of results) {
        const perEvent = r.events > 1 ? (r.during.task / r.events).toFixed(1) : '';
        console.log(
            `| ${r.name} | ${r.events} | ${r.wallMs} | ${r.during.task} | ${r.during.script} | ${r.during.layout + r.during.style} | ${r.trailing.task} | ${r.commits} | ${r.commitMs} | ${r.vizRenders} | ${perEvent} |`
        );
    }
    for (const r of results) {
        if (!r.profile) continue;
        console.log(`\n### ${r.name} — top self time (ms)`);
        for (const e of r.profile.self.slice(0, 10)) console.log(`- ${e.ms}  ${e.fn}`);
        console.log(`### ${r.name} — top inclusive time (ms)`);
        for (const e of r.profile.inclusive.slice(0, 12)) console.log(`- ${e.ms}  ${e.fn}`);
    }
    const extras = results.filter((r) => r.dotFilterInSyncAfter500ms !== undefined || r.pickMs !== undefined || r.zoom !== undefined || r.clickedId !== undefined);
    for (const r of extras) {
        const { name, dotFilterInSyncImmediately, dotFilterInSyncAfter500ms, pickMs, hoverHits, zoom, clickedId, selectedId } = r;
        console.log(`\n[extra] ${name}: ${JSON.stringify({ dotFilterInSyncImmediately, dotFilterInSyncAfter500ms, pickMs, hoverHits, zoom, clickedId, selectedId })}`);
    }
    console.log(`\n[perf] results written to ${path.relative(clientRoot, outFile)}`);
}

main().catch((e) => {
    console.error(e);
    process.exit(1);
});

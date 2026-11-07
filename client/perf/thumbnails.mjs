#!/usr/bin/env node
// Thumbnail atlas residency check, in headless Chromium against the mock API
// serving a real (synthetic) atlas — the regression test for "tiles appear
// seconds after the title band switches, on every zoom-in":
//
//   node perf/thumbnails.mjs [--points 600] [--no-build] [--steps 80] [--screenshot <dir>]
//
// It opens the map, waits for the stream, and then zooms across the
// progressive-disclosure threshold three times (in, out, in), checking at
// each stage that
//   1. every atlas layer is MOUNTED while hidden (invisible, no data) — so
//      deck.gl loads its texture at open, not on the first zoom-in;
//   2. the texture that was resident at open is the SAME object when the
//      layer turns visible, and again after a zoom-out + zoom-in (deck.gl
//      frees an atlas texture when its layer leaves the layer list);
//   3. the mock served the atlas PNG exactly once for the whole run.
// Exit code 1 on any failed expectation; the report prints either way.
// `--screenshot <dir>` keeps the GPU draw pass (software GL, slow) and
// writes overview.png / thumbnails.png there, to eyeball that tiles draw.
// Pass PERF_SRC_DIR / PERF_OUT_DIR (see README) to run it against a baseline
// build of another checkout.
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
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
const POINTS = Number(argValue('--points', '600'));
const MAX_STEPS = Number(argValue('--steps', '80'));
const NO_BUILD = args.includes('--no-build');
const SCREENSHOT_DIR = argValue('--screenshot', '');
const PORT = Number(process.env.PERF_PORT || 4173);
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
    const url = `http://localhost:${PORT}/`;
    for (let i = 0; i < 100; i++) {
        try {
            if ((await fetch(url)).ok) return { proc: p, url };
        } catch {}
        await sleep(100);
    }
    throw new Error('vite preview did not start');
}

// Runs in the page: the thumbnail (atlas) layers as deck.gl holds them now.
const inspectLayers = () => {
    const deck = window.__perf.deck;
    return deck.layerManager
        .getLayers()
        .filter((l) => l.id.startsWith('thumbnail-layer-'))
        .map((l) => {
            // luma.gl textures are not extensible, so identity is read off
            // their id (unique per texture created on the device).
            const tex = l.state?.iconManager?.getTexture?.() || null;
            return {
                id: l.id,
                visible: !!l.props.visible,
                points: l.props.data?.length ?? 0,
                loaded: l.isLoaded,
                texture: tex ? String(tex.id) : null,
            };
        });
};

const failures = [];
const expect = (ok, msg) => {
    console.log(`${ok ? '  ok ' : 'FAIL '} ${msg}`);
    if (!ok) failures.push(msg);
};

async function main() {
    if (!NO_BUILD) {
        console.log('[thumbs] building harness bundle…');
        await sh(process.execPath, [VITE_BIN, 'build', '-c', 'perf/vite.config.mjs'], {
            env: { ...process.env, PERF_PORT: String(PORT) },
        });
    }
    const { chromium } = require(PLAYWRIGHT);
    const preview = await startPreview();
    const ds = buildSyntheticDataset({ n: POINTS, slug: DEFAULT_SLUG });
    const mockServer = await startMockApi(ds, PORT + 2, { atlas: true });
    const atlasFetches = async () =>
        (await (await fetch(`http://localhost:${PORT + 2}/__stats`)).json()).atlasFetches;

    const browser = await chromium.launch({
        headless: true,
        args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
    });
    try {
        const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
        page.on('pageerror', (e) => console.log('[page error]', e.message));
        page.on('console', (m) => {
            const t = m.text();
            if (m.type() === 'error' && !t.includes('WebSocket') && !t.includes('mock-ws')) {
                console.log('[console error]', t.slice(0, 300));
            }
        });
        await page.goto(`${preview.url}?slug=${DEFAULT_SLUG}${SCREENSHOT_DIR ? '' : '&nodraw=1'}`);
        await page.waitForFunction(() => window.__perf && (window.__perf.ready || window.__perf.bootError), null, {
            timeout: 300000,
            polling: 200,
        });
        const bootError = await page.evaluate(() => window.__perf.bootError);
        if (bootError) throw new Error(`harness boot failed: ${bootError}`);
        // Let the first render after `ready` settle.
        await sleep(500);

        // ---- 1. at the overview: mounted, hidden, texture resident
        console.log(`\n[thumbs] ${POINTS} points; at the overview (zoom ${(await zoom(page)).toFixed(2)})`);
        let layers = await page.evaluate(inspectLayers);
        expect(layers.length > 0, `atlas layer(s) mounted while thumbnails are hidden: ${JSON.stringify(layers)}`);
        expect(layers.every((l) => !l.visible && l.points === 0), 'hidden layers are invisible and carry no points');
        const tOpen = Date.now();
        const resident = await page
            .waitForFunction(
                () =>
                    window.__perf.deck.layerManager
                        .getLayers()
                        .filter((l) => l.id.startsWith('thumbnail-layer-'))
                        .every((l) => l.state?.iconManager?.getTexture?.()),
                null,
                { timeout: 15000, polling: 100 }
            )
            .then(() => true)
            .catch(() => false);
        expect(resident, `atlas texture resident before any zoom-in (${Date.now() - tOpen} ms after ready)`);
        // The textures resident at open, by id; a reload would be a new one.
        const atOpen = Object.fromEntries((await page.evaluate(inspectLayers)).map((l) => [l.id, l.texture]));
        const sameTextures = (ls) => ls.length > 0 && ls.every((l) => l.texture !== null && l.texture === atOpen[l.id]);
        console.log(`[thumbs] textures at open: ${JSON.stringify(atOpen)}`);
        expect((await atlasFetches()) === 1, `the atlas PNG was downloaded once (${await atlasFetches()})`);
        await shot(page, 'overview');

        // ---- 2. zoom in until the tiles show
        const first = await zoomUntil(page, (ls) => ls.some((l) => l.visible), -1);
        console.log(`[thumbs] zoomed in to ${first.zoom.toFixed(2)} in ${first.steps} wheel steps`);
        layers = first.layers;
        expect(layers.some((l) => l.visible && l.points > 0), `thumbnails visible with points: ${JSON.stringify(layers)}`);
        expect(sameTextures(layers), 'the texture drawn is the one loaded at open (no reload on zoom-in)');
        expect(layers.every((l) => l.loaded), 'layer reports loaded the moment it turns visible (no wait for the atlas)');
        await shot(page, 'thumbnails');

        // ---- 3. zoom out: hidden again, still mounted, texture kept
        const out = await zoomUntil(page, (ls) => ls.every((l) => !l.visible), +1);
        console.log(`[thumbs] zoomed out to ${out.zoom.toFixed(2)} in ${out.steps} wheel steps`);
        expect(out.layers.length > 0, 'atlas layers stay mounted after zooming out');
        expect(sameTextures(out.layers), 'the texture survives the zoom-out (layer not finalized)');

        // ---- 4. zoom back in: no second download, no new texture
        const again = await zoomUntil(page, (ls) => ls.some((l) => l.visible), -1);
        console.log(`[thumbs] zoomed in again to ${again.zoom.toFixed(2)} in ${again.steps} wheel steps`);
        expect(again.layers.some((l) => l.visible && l.points > 0), 'thumbnails visible again');
        expect(
            sameTextures(again.layers) && again.layers.every((l) => l.loaded),
            'second zoom-in draws the same texture at once'
        );
        const fetches = await atlasFetches();
        expect(fetches === 1, `the atlas PNG was downloaded exactly once for the whole run (${fetches})`);
    } finally {
        await browser.close();
        preview.proc.kill();
        mockServer.close();
    }

    console.log(failures.length ? `\n[thumbs] ${failures.length} expectation(s) FAILED` : '\n[thumbs] all expectations met');
    process.exit(failures.length ? 1 : 0);
}

const zoom = (page) => page.evaluate(() => window.__perf.deck.getViewports()[0].zoom);

async function shot(page, name) {
    if (!SCREENSHOT_DIR) return;
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
    await sleep(1500); // let software GL finish the frame
    const file = path.join(SCREENSHOT_DIR, `${name}.png`);
    await page.screenshot({ path: file });
    console.log(`[thumbs] screenshot ${file}`);
}

// Wheel at the viewport centre one notch at a time until `done(layers)`.
async function zoomUntil(page, done, direction) {
    await page.mouse.move(800, 500);
    for (let steps = 1; steps <= MAX_STEPS; steps++) {
        await page.mouse.wheel(0, 100 * direction);
        await sleep(60);
        const layers = await page.evaluate(inspectLayers);
        if (done(layers)) {
            // One more settle so the render that flipped visibility is final.
            await sleep(100);
            return { steps, zoom: await zoom(page), layers: await page.evaluate(inspectLayers) };
        }
    }
    const layers = await page.evaluate(inspectLayers);
    return { steps: MAX_STEPS, zoom: await zoom(page), layers };
}

main().catch((err) => {
    console.error(err);
    process.exit(2);
});

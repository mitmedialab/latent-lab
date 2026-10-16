// Vite config for the map perf harness (see perf/README.md). Built with the
// vite that vitest ships, so no new dependency:
//   node node_modules/.pnpm/node_modules/vite/bin/vite.js build -c perf/vite.config.mjs
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';

const here = path.dirname(fileURLToPath(import.meta.url));
// PERF_SRC_DIR points the bundle at another checkout of client/src (it must
// live under client/ so bare imports still resolve from client/node_modules),
// e.g. perf/.base/client/src extracted with `git archive` for a baseline build.
const src = process.env.PERF_SRC_DIR
    ? path.resolve(process.env.PERF_SRC_DIR)
    : path.resolve(here, '../src');
const stubs = path.resolve(here, 'harness/stubs');
const PORT = Number(process.env.PERF_PORT || 4173);
const mode = process.env.PERF_MODE === 'development' ? 'development' : 'production';

export default {
    root: path.resolve(here, 'harness'),
    // The app's static assets (brand glyphs, favicons), so branded chrome
    // that loads from /brand/... renders in the harness too.
    publicDir: path.resolve(here, '../public'),
    base: '/',
    mode,
    plugins: [react()],
    define: {
        'process.env.NODE_ENV': JSON.stringify(mode),
        'process.env.NEXT_PUBLIC_API_URL': JSON.stringify(
            `http://localhost:${PORT}/mock-api`
        ),
        'process.env.NEXT_PUBLIC_WEBSOCKET_URL': JSON.stringify(
            `ws://localhost:${PORT}/mock-ws`
        ),
        // PERF_BRAND / PERF_SURFACE pick the branded build (ADR-074) — the
        // perf numbers are the platform's; record-demo.mjs records each brand.
        'process.env.NEXT_PUBLIC_LATENTLAB_APP': JSON.stringify(process.env.PERF_BRAND || 'platform'),
        'process.env.NEXT_PUBLIC_LATENTLAB_SURFACE': JSON.stringify(process.env.PERF_SURFACE || 'web'),
        'process.env.NEXT_PUBLIC_FILESCAPE_DMG_URL': JSON.stringify(''),
        'process.env.INTERNAL_API_URL': JSON.stringify(''),
        'process.env': '{}',
    },
    resolve: {
        alias: [
            { find: /^@\//, replacement: `${src}/` },
            { find: /^next\/navigation$/, replacement: `${stubs}/next-navigation.ts` },
            { find: /^next\/link$/, replacement: `${stubs}/next-link.tsx` },
            { find: /^next\/image$/, replacement: `${stubs}/next-image.tsx` },
            { find: /^next\/dynamic$/, replacement: `${stubs}/next-dynamic.tsx` },
            { find: /^next-auth\/react$/, replacement: `${stubs}/next-auth-react.tsx` },
            // Profiling build so <Profiler onRender> fires in a production bundle.
            { find: /^react-dom\/client$/, replacement: `${stubs}/react-dom-client-profiling.ts` },
            { find: /^react-dom$/, replacement: 'react-dom/profiling' },
        ],
    },
    build: {
        // PERF_OUT_DIR lets two builds (e.g. baseline vs fix) sit side by side.
        outDir: process.env.PERF_OUT_DIR
            ? path.resolve(process.env.PERF_OUT_DIR)
            : path.resolve(here, 'dist'),
        emptyOutDir: true,
        // Keep identifiers so CPU profiles name the real functions.
        minify: false,
        sourcemap: false,
        target: 'es2020',
        chunkSizeWarningLimit: 20000,
    },
    // /mock-api is proxied to the Node mock server (perf/mock-api.mjs) so the
    // page sees a same-origin API.
    preview: {
        port: PORT,
        strictPort: true,
        host: 'localhost',
        proxy: {
            '/mock-api': {
                target: `http://localhost:${PORT + 2}`,
                rewrite: (p) => p.replace(/^\/mock-api/, ''),
            },
        },
    },
    server: { port: PORT, strictPort: true, host: 'localhost' },
    logLevel: 'warn',
};

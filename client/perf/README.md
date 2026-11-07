# Map performance harness

Reproducible main-thread measurements of the dataset map at 100k+ points,
without a backend: a Vite page mounts the real page component
(`src/components/features/visualization.tsx`, Next/auth modules stubbed) against
a mock API serving a deterministic synthetic dataset, and a Playwright driver
pans, wheel-zooms, hovers, clicks, toggles Color By and scrubs the timeline
while recording Chrome DevTools metrics, React commits and a CPU profile.

```bash
cd client
node perf/run.mjs --label before            # builds the harness, runs 120k points
node perf/run.mjs --label after --no-build  # reuse the last build
node perf/run.mjs --points 5000             # small-dataset check
node perf/run.mjs --draw                    # keep the GPU draw pass (slow without a GPU)
node perf/diagnose.mjs --action wheel       # which deck.gl attributes one interaction invalidates
node perf/debug.mjs --points 20000          # stream the page console while it loads
node perf/longtasks.mjs --points 120000 --profile   # every main-thread long task during the load + CPU attribution
PERF_PAGE_LATENCY_MS=500 node perf/longtasks.mjs    # …with a real deployment's per-page round trip
node perf/compare-results.mjs perf/results/before-*.json perf/results/after-*.json
node perf/thumbnails.mjs --points 600       # thumbnail atlas residency across zoom (exit 1 = regression)
node perf/thumbnails.mjs --no-build --screenshot perf/shots-thumbs   # …and draw the tiles (software GL)

# Pixel comparison of two builds across 13 map states (colour-by, hierarchy
# shading, timeline window, highlights, selection, title band, snap-to-grid):
mkdir -p perf/.base && git -C .. archive origin/main client/src | tar -x -C perf/.base
PERF_SRC_DIR=perf/.base/client/src PERF_OUT_DIR=perf/dist-baseline \
  node node_modules/.pnpm/node_modules/vite/bin/vite.js build -c perf/vite.config.mjs
PERF_OUT_DIR=perf/dist-baseline node perf/screenshots.mjs --out perf/shots-baseline
node node_modules/.pnpm/node_modules/vite/bin/vite.js build -c perf/vite.config.mjs
node perf/screenshots.mjs --out perf/shots-after
node perf/compare-screenshots.mjs perf/shots-baseline perf/shots-after
```

`thumbnails.mjs` is a pass/fail check rather than a measurement: the mock
serves a synthetic thumbnail atlas (`perf/atlas.mjs`, the PNG `no-cache` like
the app server) and the driver zooms across the progressive-disclosure
threshold in, out and in again, asserting that every atlas layer stays
mounted while hidden, that the texture resident at open is the one drawn
after each zoom-in, and that the PNG was downloaded exactly once. Before the
fix it guards, each zoom-in re-created the layers and re-downloaded, decoded
and uploaded every atlas (seconds on a real deployment); run it against a
baseline build with `PERF_SRC_DIR` / `PERF_OUT_DIR` as above to see it fail.

Results print as a markdown table and are written to `perf/results/*.json`
(git-ignored). The harness uses the `vite` that `vitest` ships, so it adds no
build dependency.

Playwright is **not** declared in `client/package.json`; install it yourself
(plus a Chromium: `npx playwright install chromium`). The scripts
`require('playwright')`, which finds a copy in `node_modules`. To use one
installed elsewhere — a global install, say — point `PLAYWRIGHT_PATH` at its
package directory:

```bash
PLAYWRIGHT_PATH="$(npm root -g)/playwright" node perf/run.mjs --label before
```

What the columns mean:

- **task / script ms** — main-thread time from `Performance.getMetrics`
  deltas during the interaction (`trailing` = the 1.5 s after it, where
  debounced work lands).
- **React commits / commit ms** — `<Profiler>` commits (the bundle aliases
  `react-dom` to its profiling build).
- **Visualization renders** — renders of the map component (every one of them
  pushes new props into deck.gl).
- **top self / inclusive time** — CPU-profile attribution per scenario.

Caveats: the container has no GPU, so by default the harness skips deck.gl's
main draw pass (`?nodraw=1`, see `harness/main.tsx`) — GPU raster time is not
measured, and the picking readback (`readPixels`) runs in software and is far
slower than on real hardware (~1.4 s per pick at 120k points, which also
breaks the 250 ms tap window of the click scenario — use
`diagnose.mjs --action click --points 20000` to see the fly-to + sidebar).
Everything else (React, deck.gl layer diffing, attribute generation, d3
contours) is the same code the browser runs.

#!/usr/bin/env node
/**
 * Renders the canonical architecture figures from docs/architecture-diagram.html:
 *
 *   docs/img/architecture-{light,dark}.png        element screenshot of #canvas, DPR 2
 *   docs/architecture-figure.pdf                  single-page vector print of the whole page
 *
 * The run-mode matrix is a plain markdown table in the README — it is not rendered here.
 *
 * Usage:  make render-arch
 *    or:  NODE_PATH="$(npm root -g)" node scripts/render-architecture.cjs
 *
 * Needs Playwright with a Chromium download (npm i -g playwright && npx playwright install chromium).
 * Light/dark are driven through the page's :root[data-theme] override hooks plus
 * prefers-color-scheme emulation, the same two knobs the page's CSS honors.
 */
const path = require('path');

let chromium;
try {
  ({ chromium } = require('playwright'));
} catch (err) {
  console.error(
    'playwright is not resolvable. Install it (npm i -g playwright && npx playwright install chromium)\n' +
    'and run via `make render-arch`, which sets NODE_PATH to the global npm root.'
  );
  process.exit(1);
}

const ROOT = path.resolve(__dirname, '..');
const PAGE = 'file://' + path.join(ROOT, 'docs', 'architecture-diagram.html');
const IMG = (name) => path.join(ROOT, 'docs', 'img', name);

async function settle(page) {
  // The page redraws its SVG wires on load, fonts.ready and resize; wait for the
  // final draw (defs + all edge groups) plus two frames so geometry is stable.
  await page.evaluate(() => document.fonts.ready);
  await page.waitForFunction(() => {
    const w = document.getElementById('wires');
    return w && w.childElementCount > 20;
  });
  await page.evaluate(
    () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  );
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const theme of ['light', 'dark']) {
      const page = await browser.newPage({
        viewport: { width: 1700, height: 2200 },
        deviceScaleFactor: 2,
      });
      await page.emulateMedia({ colorScheme: theme });
      await page.goto(PAGE, { waitUntil: 'load' });
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await settle(page);

      await page.locator('#canvas').screenshot({ path: IMG(`architecture-${theme}.png`) });
      console.log(`wrote docs/img/architecture-${theme}.png`);

      if (theme === 'light') {
        // One tall vector page sized to the content — no mid-canvas page break.
        const height = await page.evaluate(() => document.documentElement.scrollHeight);
        await page.pdf({
          path: path.join(ROOT, 'docs', 'architecture-figure.pdf'),
          printBackground: true,
          width: '1620px',
          height: `${height + 40}px`,
          pageRanges: '1',
        });
        console.log('wrote docs/architecture-figure.pdf');
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
})().catch((err) => { console.error(err); process.exit(1); });

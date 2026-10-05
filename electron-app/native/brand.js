/**
 * Presentation of the branded app in the launcher's own windows (ADR-074).
 *
 * The client bundle carries its brand at build time, but the splash and
 * first-run setup pages are the launcher's — plain HTML served before any
 * service is up — so they need the brand handed to them. `packageBrand()`
 * reads it from the packaged package.json (`build:mac:<brand>` bakes it via
 * `-c.extraMetadata.brand`), and `presentationFor()` maps it to what those
 * pages show: the wordmark, the icon and the palette. Pure; no Electron.
 *
 * Brand rule: the wordmark is `filescape`, lower-case f — the titles are
 * phrased so it never has to start a sentence.
 */

'use strict';

const PRESENTATIONS = {
  platform: {
    brand: 'platform',
    name: 'Latent Lab',
    startingTitle: 'Latent Lab is starting…',
    setupTitle: 'Setting up Latent Lab',
    // Relative to static/, where the pages live.
    icon: '../build/icons/icon_white.png',
    theme: 'dark',
  },
  filescape: {
    brand: 'filescape',
    name: 'filescape',
    startingTitle: 'Starting filescape…',
    setupTitle: 'Setting up filescape',
    icon: '../build/icons/filescape/icon-small.svg',
    // The brand is theme-locked to light (client/src/styles/brands/filescape.css).
    theme: 'light',
  },
};

/**
 * The presentation for a packaged brand. Unknown or missing brands (a plain
 * `electron .` dev run, an older package.json) fall back to the platform
 * look, exactly as the client falls back to LATENTLAB_APP=platform.
 */
function presentationFor(brand) {
  const key = typeof brand === 'string' ? brand.trim().toLowerCase() : '';
  return PRESENTATIONS[key] || PRESENTATIONS.platform;
}

/**
 * Query parameters for `BrowserWindow.loadFile(page, { query })`. The pages
 * apply exactly what they are given (title, icon, theme) — they carry no
 * brand table of their own, so this module is the one place that decides
 * what the launcher shows. `page` is 'splash' or 'setup'.
 */
function pageQuery(brand, page = 'splash') {
  const p = presentationFor(brand);
  return {
    brand: p.brand,
    name: p.name,
    title: page === 'setup' ? p.setupTitle : p.startingTitle,
    icon: p.icon,
    theme: p.theme,
  };
}

module.exports = { PRESENTATIONS, presentationFor, pageQuery };

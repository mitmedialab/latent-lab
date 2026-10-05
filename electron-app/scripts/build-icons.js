#!/usr/bin/env node
/**
 * Render a brand's macOS app icon set from its SVG sources (ADR-074).
 *
 *   node scripts/build-icons.js --brand filescape
 *
 * Reads  build/icons/<brand>/icon.svg        (≥128px, full-detail plate)
 *        build/icons/<brand>/icon-small.svg  (16–64px simplified variant;
 *                                             falls back to icon.svg)
 * Writes build/icons/<brand>.iconset/*.png   (the 10 Apple iconset sizes)
 *        build/icons/<brand>.icns            (macOS only, via iconutil)
 *
 * Rasterisation uses `sharp` from the client's node_modules — it is already
 * installed by the time `prebuild:mac:*` runs `build-client.sh`. The PNG
 * step is portable; `iconutil` exists only on macOS, so elsewhere the
 * iconset is produced and the .icns step is skipped with a notice.
 */

const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { createRequire } = require('module');

const ROOT = path.resolve(__dirname, '..');
const CLIENT_NODE_MODULES = path.resolve(ROOT, '..', 'client', 'node_modules') + path.sep;

// Apple iconset entries: [filename, pixel size]. Sizes ≤ 64px use the
// simplified source per the filescape handoff (Dock/Finder legibility).
const ICONSET = [
  ['icon_16x16.png', 16],
  ['icon_16x16@2x.png', 32],
  ['icon_32x32.png', 32],
  ['icon_32x32@2x.png', 64],
  ['icon_128x128.png', 128],
  ['icon_128x128@2x.png', 256],
  ['icon_256x256.png', 256],
  ['icon_256x256@2x.png', 512],
  ['icon_512x512.png', 512],
  ['icon_512x512@2x.png', 1024],
];
const SMALL_MAX = 64;

function parseArgs(argv) {
  const i = argv.indexOf('--brand');
  const brand = i >= 0 ? argv[i + 1] : null;
  if (!brand) {
    console.error('usage: build-icons.js --brand <brand>');
    process.exit(2);
  }
  return { brand };
}

function loadSharp() {
  try {
    return createRequire(CLIENT_NODE_MODULES)('sharp');
  } catch (e) {
    console.error(`sharp not found under ${CLIENT_NODE_MODULES} — run \`pnpm install\` in client/ first (${e.message})`);
    process.exit(1);
  }
}

async function buildIconset({ brand, sharp }) {
  const srcDir = path.join(ROOT, 'build', 'icons', brand);
  const big = path.join(srcDir, 'icon.svg');
  const small = fs.existsSync(path.join(srcDir, 'icon-small.svg'))
    ? path.join(srcDir, 'icon-small.svg')
    : big;
  if (!fs.existsSync(big)) {
    console.error(`missing ${big}`);
    process.exit(1);
  }
  const outDir = path.join(ROOT, 'build', 'icons', `${brand}.iconset`);
  fs.rmSync(outDir, { recursive: true, force: true });
  fs.mkdirSync(outDir, { recursive: true });

  for (const [name, px] of ICONSET) {
    const src = px <= SMALL_MAX ? small : big;
    // density scales the SVG's intrinsic 1024px viewBox to the target size
    // before rasterising, so strokes stay crisp instead of being downsampled.
    await sharp(src, { density: Math.max(72, Math.round((72 * px) / 1024)) })
      .resize(px, px)
      .png()
      .toFile(path.join(outDir, name));
  }
  return outDir;
}

function buildIcns({ brand, iconsetDir }) {
  const icns = path.join(ROOT, 'build', 'icons', `${brand}.icns`);
  if (process.platform !== 'darwin') {
    console.log(`iconset ready at ${iconsetDir}; .icns skipped (iconutil is macOS-only)`);
    return null;
  }
  execFileSync('iconutil', ['-c', 'icns', iconsetDir, '-o', icns], { stdio: 'inherit' });
  return icns;
}

async function main() {
  const { brand } = parseArgs(process.argv.slice(2));
  const sharp = loadSharp();
  const iconsetDir = await buildIconset({ brand, sharp });
  const icns = buildIcns({ brand, iconsetDir });
  console.log(`icons for ${brand}: ${ICONSET.length} PNGs${icns ? ` → ${path.relative(ROOT, icns)}` : ''}`);
}

if (require.main === module) {
  main().catch((e) => {
    console.error(e);
    process.exit(1);
  });
}

module.exports = { ICONSET, SMALL_MAX, buildIconset };

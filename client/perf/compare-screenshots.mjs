#!/usr/bin/env node
// Pixel comparison of two screenshot directories produced by screenshots.mjs.
//   node perf/compare-screenshots.mjs perf/shots-baseline perf/shots-after
import path from 'node:path';
import fs from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const sharp = require('sharp');

const [dirA, dirB] = process.argv.slice(2);
if (!dirA || !dirB) {
    console.error('usage: compare-screenshots.mjs <dirA> <dirB>');
    process.exit(2);
}
const names = fs.readdirSync(dirA).filter((f) => f.endsWith('.png')).sort();
let worst = 0;
console.log('| state | differing pixels | % of image | max channel delta |');
console.log('|---|---:|---:|---:|');
for (const name of names) {
    const fb = path.join(dirB, name);
    if (!fs.existsSync(fb)) {
        console.log(`| ${name} | missing in ${dirB} | | |`);
        continue;
    }
    const a = await sharp(path.join(dirA, name)).raw().toBuffer({ resolveWithObject: true });
    const b = await sharp(fb).raw().toBuffer({ resolveWithObject: true });
    if (a.info.width !== b.info.width || a.info.height !== b.info.height) {
        console.log(`| ${name} | size differs | | |`);
        worst = Math.max(worst, 1);
        continue;
    }
    const ch = a.info.channels;
    const n = a.info.width * a.info.height;
    let diff = 0;
    let maxDelta = 0;
    for (let i = 0; i < n; i++) {
        let d = 0;
        for (let c = 0; c < ch; c++) {
            const delta = Math.abs(a.data[i * ch + c] - b.data[i * ch + c]);
            if (delta > d) d = delta;
        }
        if (d > 0) {
            diff += 1;
            if (d > maxDelta) maxDelta = d;
        }
    }
    const pct = (100 * diff) / n;
    worst = Math.max(worst, pct);
    console.log(`| ${name.replace('.png', '')} | ${diff} | ${pct.toFixed(3)}% | ${maxDelta} |`);
}
console.log(`\nworst case: ${worst.toFixed(3)}% of pixels differ`);

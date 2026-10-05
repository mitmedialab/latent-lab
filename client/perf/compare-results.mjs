#!/usr/bin/env node
// Side-by-side comparison of two perf/run.mjs result files.
//   node perf/compare-results.mjs perf/results/baseline-*.json perf/results/after-*.json
import fs from 'node:fs';

const [fileA, fileB] = process.argv.slice(2);
if (!fileA || !fileB) {
    console.error('usage: compare-results.mjs <before.json> <after.json>');
    process.exit(2);
}
const a = JSON.parse(fs.readFileSync(fileA, 'utf8'));
const b = JSON.parse(fs.readFileSync(fileB, 'utf8'));
const byName = (r) => new Map(r.results.map((s) => [s.name, s]));
const A = byName(a);
const B = byName(b);
const fmt = (n) => (n === undefined ? '' : Math.round(n).toLocaleString('en-US'));
const ratio = (x, y) => (y > 0 ? `${(x / y).toFixed(1)}×` : '');

console.log(`| scenario | ${a.label} task ms | ${b.label} task ms | speed-up | ${a.label} ms/event | ${b.label} ms/event | ${a.label} map renders | ${b.label} map renders |`);
console.log('|---|---:|---:|---:|---:|---:|---:|---:|');
for (const [name, sa] of A) {
    const sb = B.get(name);
    if (!sb) continue;
    const ta = sa.during.task + sa.trailing.task;
    const tb = sb.during.task + sb.trailing.task;
    const pea = sa.events > 1 ? (sa.during.task / sa.events).toFixed(1) : '';
    const peb = sb.events > 1 ? (sb.during.task / sb.events).toFixed(1) : '';
    console.log(`| ${name} | ${fmt(ta)} | ${fmt(tb)} | ${ratio(ta, tb)} | ${pea} | ${peb} | ${sa.vizRenders} | ${sb.vizRenders} |`);
}
console.log('\n(task ms = main-thread time during the interaction plus the 1.5 s after it; GPU excluded)');

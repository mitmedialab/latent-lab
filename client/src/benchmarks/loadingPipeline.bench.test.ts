/**
 * Synthetic cost model of the progressive-load render pipeline.
 *
 * Simulates the per-commit work the map does as chunks arrive: store append
 * → mergeOverview → mapClusterFields → color maps → scale functions →
 * createFormattedData. Reports total main-thread ms for a 100k-point load
 * under a given commit schedule. Run with LOAD_BENCH=1 (skipped otherwise).
 */
import { describe, it } from 'vitest';
import { mergeOverview } from '@/components/Visualization/utils/mergeOverview';
import {
    buildColorMap,
    buildDatasetColorMap,
    buildHybridDatasetColorMap,
    collectColorCategories,
    collectDatasetIds,
    collectHybridCategories,
    createColorMap,
    createDatasetColorMap,
    createFormattedData,
    createHybridDatasetColorMap,
    mapClusterFields,
    ColorCategoryState,
    DatasetIdState,
    HybridCategoryState,
} from '@/components/Visualization/utils/data';
import { isPrefixExtension } from '@/components/Visualization/utils/incremental';
import { createScaleFunctions } from '@/components/Visualization/utils/transform';
import { interpolateRainbow } from 'd3-scale-chromatic';
import Data from '@/types/Data';

const N = Number(process.env.LOAD_BENCH_N ?? 100000);

function makeDataset(n: number): Data[] {
    const out: Data[] = [];
    for (let i = 0; i < n; i++) {
        const k = i % 50;
        const h = (i % 120) - 1;
        out.push({
            id: i + 1,
            object_id: i + 1,
            x: Math.cos(k) * 5 + ((i * 7919) % 1000) / 500,
            y: Math.sin(k) * 5 + ((i * 104729) % 1000) / 500,
            group: `g${i % 7}`,
            title: `Wind turbine blade pitch control ${i}`,
            date: '2015-03-04',
            dataset_id: 1,
            reducer_id: 1,
            sisters: 0,
            cluster_topic: `topic ${k}`,
            cluster: k,
            hdbscan_cluster: h,
            kmeans_cluster_topic: `ktopic ${k}`,
            hdbscan_cluster_topic: h === -1 ? undefined : `htopic ${h}`,
        } as Data);
    }
    return out;
}

function* schedule(kind: 'old' | 'new', total: number): Generator<number> {
    let offset = 0;
    if (kind === 'old') {
        // FIRST_CHUNK_SIZE=200 then CHUNK_SIZE=500, one commit per chunk.
        while (offset < total) {
            const size = offset === 0 ? 200 : 500;
            const n = Math.min(size, total - offset);
            offset += n;
            yield n;
        }
    } else {
        // Adaptive: 200, then doubling to 4000, commits batched by frame.
        let size = 200;
        while (offset < total) {
            const n = Math.min(size, total - offset);
            offset += n;
            yield n;
            size = Math.min(size * 2, 4000);
        }
    }
}

function runPipeline(all: Data[], commits: number[]) {
    const overview = all.slice(0, 1000).map((p) => ({
        id: p.id, object_id: p.id, x: p.x, y: p.y, group: '', title: '', date: '',
        dataset_id: 1, reducer_id: 0, sisters: 0,
    })) as Data[];
    const bounds = { xMin: -8, xMax: 8, yMin: -8, yMax: 8 };
    let dataPoints: Data[] = [];
    let offset = 0;
    const t0 = performance.now();
    let steps = 0;
    for (const n of commits) {
        const chunk = all.slice(offset, offset + n);
        offset += n;
        dataPoints = [...dataPoints, ...chunk]; // appendDataPoints
        const renderData = mergeOverview(dataPoints, overview);
        const mapped = mapClusterFields(renderData, 'hdbscan');
        const colorMap = createColorMap(dataPoints, true, false, interpolateRainbow, 'cluster');
        const datasetColorMap = createDatasetColorMap(dataPoints);
        const hybrid = createHybridDatasetColorMap(dataPoints, true, false, 'cluster');
        const { transformX, transformY } = createScaleFunctions(
            renderData, { width: 1400, height: 900 }, 100, false, bounds
        );
        const formatted = createFormattedData(
            mapped, colorMap, datasetColorMap, transformX, transformY, Infinity,
            false, [], true, false, hybrid.colorMap, undefined, undefined,
            undefined, null, null, 'light', 'cluster', 'date', null
        );
        steps += formatted.length;
    }
    return { ms: performance.now() - t0, commits: commits.length, rowsFormatted: steps };
}

/**
 * The incremental pipeline (what Visualization/index.tsx + useColorMaps do
 * now): category collectors resume from the previous length and keep their
 * colour maps by identity when nothing new appeared; mapClusterFields /
 * createFormattedData run only over appended rows; the scale comes from the
 * server bounds (no per-commit median sort).
 */
function runIncrementalPipeline(all: Data[], commits: number[]) {
    const overview = all.slice(0, 1000).map((p) => ({
        id: p.id, object_id: p.id, x: p.x, y: p.y, group: '', title: '', date: '',
        dataset_id: 1, reducer_id: 0, sisters: 0, placeholder: true,
        cluster: p.cluster, hdbscan_cluster: p.hdbscan_cluster,
        cluster_topic: p.cluster_topic, hdbscan_cluster_topic: p.hdbscan_cluster_topic,
        kmeans_cluster_topic: p.kmeans_cluster_topic,
    })) as Data[];
    const bounds = { xMin: -8, xMax: 8, yMin: -8, yMax: 8 };
    const { transformX, transformY } = createScaleFunctions(
        [], { width: 1400, height: 900 }, 100, false, bounds, { x: 0, y: 0 }
    );
    let dataPoints: Data[] = [];
    let offset = 0;
    // caches, as the hooks keep them
    let cc: { input: Data[]; state: ColorCategoryState } | null = null;
    let dc: { input: Data[]; state: DatasetIdState } | null = null;
    let hc: { input: Data[]; state: HybridCategoryState } | null = null;
    let colorMap = new Map<string, Uint8Array>();
    let datasetColorMap = new Map<number, Uint8Array>();
    let hybrid = new Map<string, Uint8Array>();
    let mapped: { input: Data[]; output: Data[] } | null = null;
    let formatted: { input: Data[]; output: any[]; key: unknown[] } | null = null;
    const t0 = performance.now();
    let steps = 0;
    let fullRebuilds = 0;
    for (const n of commits) {
        const chunk = all.slice(offset, offset + n);
        offset += n;
        dataPoints = dataPoints.concat(chunk); // appendDataPoints
        // --- useColorMaps (incremental folds) ---
        const ext = (c: { input: Data[] } | null) => c && isPrefixExtension(c.input, dataPoints);
        const ccState = collectColorCategories(dataPoints, ext(cc) ? cc!.input.length : 0, ext(cc) ? cc!.state : null, true, false, 'cluster');
        if (!cc || ccState !== cc.state) colorMap = buildColorMap(ccState, interpolateRainbow, false);
        cc = { input: dataPoints, state: ccState };
        const dcState = collectDatasetIds(dataPoints, ext(dc) ? dc!.input.length : 0, ext(dc) ? dc!.state : null);
        if (!dc || dcState !== dc.state) datasetColorMap = buildDatasetColorMap(dcState);
        dc = { input: dataPoints, state: dcState };
        const hcState = collectHybridCategories(dataPoints, ext(hc) ? hc!.input.length : 0, ext(hc) ? hc!.state : null, true, false, 'cluster');
        if (!hc || hcState !== hc.state) hybrid = buildHybridDatasetColorMap(hcState).colorMap;
        hc = { input: dataPoints, state: hcState };
        // --- renderData / mappedData / formattedData ---
        const renderData = mergeOverview(dataPoints, overview);
        let mappedOut: Data[];
        if (mapped && isPrefixExtension(mapped.input, renderData)) {
            mappedOut = mapped.output.concat(mapClusterFields(renderData.slice(mapped.input.length), 'hdbscan'));
        } else {
            mappedOut = mapClusterFields(renderData, 'hdbscan');
        }
        mapped = { input: renderData, output: mappedOut };
        const key = [colorMap, datasetColorMap, hybrid, transformX];
        const fmt = (items: Data[]) => createFormattedData(
            items, colorMap, datasetColorMap, transformX, transformY, Infinity,
            false, [], true, false, hybrid, undefined, undefined,
            undefined, null, null, 'light', 'cluster', 'date', null
        );
        let out: any[];
        if (formatted && formatted.key.every((k, i) => k === key[i]) && isPrefixExtension(formatted.input, mappedOut)) {
            const added = fmt(mappedOut.slice(formatted.input.length));
            steps += added.length;
            out = formatted.output.concat(added);
        } else {
            out = fmt(mappedOut);
            steps += out.length;
            fullRebuilds += 1;
        }
        formatted = { input: mappedOut, output: out, key };
    }
    return { ms: performance.now() - t0, commits: commits.length, rowsFormatted: steps, fullRebuilds };
}

describe.skipIf(!process.env.LOAD_BENCH)('loading pipeline cost model', () => {
    it('old vs new commit schedules', () => {
        const all = makeDataset(N);
        const old = runPipeline(all, Array.from(schedule('old', N)));
        const neu = runPipeline(all, Array.from(schedule('new', N)));
        const inc = runIncrementalPipeline(all, Array.from(schedule('new', N)));
        // process.stdout, not console: vitest buffers console output per
        // test and the benchmark lines must survive a passing run.
        process.stdout.write(
            `[bench] N=${N}\n` +
                `  old schedule, full rebuild per commit: commits=${old.commits} total=${Math.round(old.ms)}ms ` +
                `rowsFormatted=${old.rowsFormatted}\n` +
                `  new schedule, full rebuild per commit: commits=${neu.commits} total=${Math.round(neu.ms)}ms ` +
                `rowsFormatted=${neu.rowsFormatted}\n` +
                `  new schedule, incremental pipeline:    commits=${inc.commits} total=${Math.round(inc.ms)}ms ` +
                `rowsFormatted=${inc.rowsFormatted} fullRebuilds=${inc.fullRebuilds}\n`
        );
    }, 600000);
});

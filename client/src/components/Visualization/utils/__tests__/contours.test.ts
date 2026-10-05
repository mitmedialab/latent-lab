import * as d3 from 'd3';
import { describe, expect, it, vi } from 'vitest';

import FormattedData from '../../types/FormattedData';
import {
    contourExtent,
    createContourData,
    createContourDataFromArrays,
    toContourPoints,
} from '../contours';
import { getFormattedDataSize } from '../transform';

// The object-based implementation this module replaced, kept verbatim as
// the oracle: the typed-array core must reproduce its output exactly.
const legacyCreateContourData = (
    formattedData: FormattedData[],
    width: number,
    height: number,
    padding: number,
    timelineRange: { min: number; max: number } | undefined
) => {
    if (timelineRange) {
        formattedData = formattedData.filter(
            (item) => item.date >= timelineRange.min && item.date <= timelineRange.max
        );
    }
    if (!formattedData.length || !isFinite(width) || !isFinite(height) || width <= 0 || height <= 0) {
        return [];
    }
    let thresholds;
    let bandwidth;
    if (formattedData.length < 1000) {
        thresholds = 8;
        bandwidth = 72;
    } else if (formattedData.length < 10000) {
        thresholds = 16;
        bandwidth = 36;
    } else {
        thresholds = 32;
        bandwidth = 18;
    }
    const contours = d3
        .contourDensity<FormattedData>()
        .x((data) => data.x)
        .y((data) => data.y)
        .size([width + 2 * padding, height + 2 * padding])
        .bandwidth(bandwidth)
        .cellSize(2)
        .thresholds(thresholds);
    return contours(formattedData).map((contour) => ({
        type: 'Feature',
        geometry: { type: 'MultiPolygon', coordinates: contour.coordinates },
    }));
};

// Deterministic pseudo-random points (mulberry32).
function makePoints(n: number, seed = 7): FormattedData[] {
    let a = seed >>> 0;
    const rng = () => {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const out: FormattedData[] = [];
    for (let i = 0; i < n; i++) {
        const cluster = i % 4;
        out.push({
            id: i,
            x: 300 + cluster * 150 + (rng() - 0.5) * 120,
            y: 250 + (cluster % 2) * 160 + (rng() - 0.5) * 120,
            color: Uint8Array.from([0, 0, 0]),
            dataset_id: 1,
            group: 'g',
            date: Math.floor(rng() * 1000),
            title: `t${i}`,
        });
    }
    return out;
}

describe('contours', () => {
    const points = makePoints(1500);
    const { width, height } = getFormattedDataSize(points);

    it('typed-array core reproduces the object-based implementation exactly', () => {
        const legacy = legacyCreateContourData(points, width, height, 64, undefined);
        const next = createContourDataFromArrays(toContourPoints(points), width, height, 64, undefined);
        expect(next.length).toBe(legacy.length);
        expect(next).toEqual(legacy);
        // The convenience wrapper is the same path.
        expect(createContourData(points, width, height, 64, undefined)).toEqual(legacy);
    });

    it('applies the timeline window in data order', () => {
        const range = { min: 200, max: 700 };
        const legacy = legacyCreateContourData(points, width, height, 64, range);
        const next = createContourDataFromArrays(toContourPoints(points), width, height, 64, range);
        expect(next).toEqual(legacy);
        expect(legacy.length).toBeGreaterThan(0);
    });

    it('returns no features for an empty window or a degenerate extent', () => {
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
        expect(createContourData(points, width, height, 64, { min: 5000, max: 6000 })).toEqual([]);
        expect(createContourData(points, 0, height, 64, undefined)).toEqual([]);
        expect(createContourData([], width, height, 64, undefined)).toEqual([]);
        warn.mockRestore();
    });

    it('contourExtent matches getFormattedDataSize', () => {
        const pts = toContourPoints(points);
        expect(contourExtent(pts.xs, pts.ys)).toEqual(getFormattedDataSize(points));
        expect(contourExtent(new Float64Array(0), new Float64Array(0))).toEqual({ width: 0, height: 0 });
        const withNaN = [...points, { ...points[0], x: NaN, y: Infinity }];
        const p2 = toContourPoints(withNaN);
        expect(contourExtent(p2.xs, p2.ys)).toEqual(getFormattedDataSize(withNaN));
    });
});

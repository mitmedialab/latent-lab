import * as d3 from 'd3';

import FormattedData from '../types/FormattedData';
import Range from '../types/Range';

/**
 * Density contours ("terrain") under the map.
 *
 * The core works on flat typed arrays so the same code runs in the contour
 * Web Worker (hooks/useContourData.ts) — d3's marching squares over a
 * ~800k-cell grid × 32 thresholds costs hundreds of milliseconds at 100k
 * points, which used to block every timeline scrub step and colour change
 * inside React's render. Point order is preserved end to end (the density
 * grid accumulates in data order), so the worker, the synchronous fallback
 * and the previous object-based implementation produce identical output.
 */

export interface ContourPoints {
    xs: Float64Array;
    ys: Float64Array;
    /** Timeline slider value per point (FormattedData.date). */
    dates: Float64Array;
}

export interface ContourFeature {
    type: 'Feature';
    geometry: { type: 'MultiPolygon'; coordinates: number[][][][] };
}

export const EMPTY_CONTOURS: ContourFeature[] = [];

export function toContourPoints(
    points: readonly Pick<FormattedData, 'x' | 'y' | 'date'>[]
): ContourPoints {
    const n = points.length;
    const xs = new Float64Array(n);
    const ys = new Float64Array(n);
    const dates = new Float64Array(n);
    for (let i = 0; i < n; i++) {
        const p = points[i];
        xs[i] = p.x;
        ys[i] = p.y;
        dates[i] = p.date;
    }
    return { xs, ys, dates };
}

/** Width/height of the finite coordinate extent (see getFormattedDataSize). */
export function contourExtent(xs: ArrayLike<number>, ys: ArrayLike<number>) {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    let anyX = false;
    let anyY = false;
    for (let i = 0; i < xs.length; i++) {
        const x = xs[i];
        if (!isFinite(x)) continue;
        anyX = true;
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
    }
    for (let i = 0; i < ys.length; i++) {
        const y = ys[i];
        if (!isFinite(y)) continue;
        anyY = true;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
    }
    if (!anyX || !anyY) return { width: 0, height: 0 };
    return { width: maxX - minX, height: maxY - minY };
}

export const createContourDataFromArrays = (
    points: ContourPoints,
    width: number,
    height: number,
    padding: number,
    timelineRange: Range | undefined
): ContourFeature[] => {
    const { xs, ys, dates } = points;
    // Indices of the points inside the timeline window, in data order.
    const indices: number[] = [];
    if (timelineRange) {
        const { min, max } = timelineRange;
        for (let i = 0; i < xs.length; i++) {
            const d = dates[i];
            if (d >= min && d <= max) indices.push(i);
        }
    } else {
        for (let i = 0; i < xs.length; i++) indices.push(i);
    }

    if (
        !indices.length ||
        !isFinite(width) ||
        !isFinite(height) ||
        width <= 0 ||
        height <= 0
    ) {
        console.warn('Skipping contour generation: invalid width/height or no data');
        return [];
    }

    let thresholds;
    let bandwidth;

    if (indices.length < 1000) {
        thresholds = 8;
        bandwidth = 72;
    } else if (indices.length < 10000) {
        thresholds = 16;
        bandwidth = 36;
    } else {
        thresholds = 32;
        bandwidth = 18;
    }

    const contours = d3
        .contourDensity<number>()
        .x((i) => xs[i])
        .y((i) => ys[i])
        .size([width + 2 * padding, height + 2 * padding])
        .bandwidth(bandwidth)
        .cellSize(2)
        .thresholds(thresholds);

    return contours(indices).map((contour) => ({
        type: 'Feature',
        geometry: {
            type: 'MultiPolygon',
            coordinates: contour.coordinates as number[][][][],
        },
    }));
};

export const createContourData = (
    formattedData: readonly Pick<FormattedData, 'x' | 'y' | 'date'>[],
    width: number,
    height: number,
    padding: number,
    timelineRange: Range | undefined
): ContourFeature[] =>
    createContourDataFromArrays(
        toContourPoints(formattedData),
        width,
        height,
        padding,
        timelineRange
    );

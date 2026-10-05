import { describe, expect, it } from 'vitest';

import FormattedData from '../../types/FormattedData';
import {
    EMPTY_POINTS,
    orthographicViewBounds,
    selectPointsInBounds,
} from '../viewportCull';

const point = (id: number, x: number, y: number): FormattedData => ({
    id,
    x,
    y,
    color: Uint8Array.from([0, 0, 0]),
    dataset_id: 1,
    group: 'g',
    date: 0,
    title: `t${id}`,
});

describe('orthographicViewBounds', () => {
    it('spans width/2^zoom world units around the target, plus the margin', () => {
        // zoom 1 → 2 px per world unit; 800×400 px viewport → 400×200 units.
        const b = orthographicViewBounds([100, 50], 1, 800, 400, 0);
        expect(b).toEqual({ xMin: -100, xMax: 300, yMin: -50, yMax: 150 });
        // margin 0.5 doubles the window on each axis.
        const m = orthographicViewBounds([100, 50], 1, 800, 400, 0.5);
        expect(m).toEqual({ xMin: -300, xMax: 500, yMin: -150, yMax: 250 });
    });

    it('treats a missing target as the origin', () => {
        const b = orthographicViewBounds(undefined, 0, 10, 10, 0);
        expect(b).toEqual({ xMin: -5, xMax: 5, yMin: -5, yMax: 5 });
        expect(orthographicViewBounds([NaN, 3], 0, 10, 10, 0).xMin).toBe(-5);
    });
});

describe('selectPointsInBounds', () => {
    const points = [point(1, 0, 0), point(2, 10, 10), point(3, 20, 20), point(4, -5, 2)];
    const bounds = { xMin: -1, xMax: 11, yMin: -1, yMax: 11 };

    it('keeps points inside the bounds in their original order', () => {
        expect(selectPointsInBounds(points, null, bounds).map((d) => d.id)).toEqual([1, 2]);
    });

    it('tests the snapped position when snap-to-grid supplies one', () => {
        const snap = new Map<number, [number, number]>([
            [3, [5, 5]], // moved inside
            [1, [50, 50]], // moved outside
        ]);
        expect(selectPointsInBounds(points, snap, bounds).map((d) => d.id)).toEqual([2, 3]);
    });

    it('returns the previous array when the selection is unchanged', () => {
        const first = selectPointsInBounds(points, null, bounds);
        const second = selectPointsInBounds(points, null, { ...bounds, xMax: 12 }, first);
        expect(second).toBe(first);
        const third = selectPointsInBounds(points, null, { ...bounds, xMax: 25, yMax: 25 }, first);
        expect(third).not.toBe(first);
        expect(third.map((d) => d.id)).toEqual([1, 2, 3]);
    });

    it('exposes a stable empty array', () => {
        expect(EMPTY_POINTS).toEqual([]);
        expect(EMPTY_POINTS).toBe(EMPTY_POINTS);
    });
});

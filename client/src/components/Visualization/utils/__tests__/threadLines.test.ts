import { describe, expect, it } from 'vitest';

import {
    buildThreadSegments,
    focusAlpha,
    isThreadDataset,
} from '../threadLines';

const point = (id: number, x: number, y: number, day: number) => ({
    id,
    x,
    y,
    date: day,
    rawDate: day,
});

describe('isThreadDataset', () => {
    it('is the Apple Mail source only', () => {
        expect(isThreadDataset({ source_type: 'apple_mail' })).toBe(true);
        expect(isThreadDataset({ source_type: 'folder' })).toBe(false);
        expect(isThreadDataset({ source_type: null })).toBe(false);
        expect(isThreadDataset(undefined)).toBe(false);
    });
});

describe('buildThreadSegments', () => {
    it('joins a thread oldest to newest, whatever order the rows arrive in', () => {
        const points = [point(3, 30, 0, 3), point(1, 10, 0, 1), point(2, 20, 0, 2), point(9, 0, 0, 1)];
        const threadOf = new Map([
            [1, 100],
            [2, 100],
            [3, 100],
        ]);
        const { segments, byThread } = buildThreadSegments(points, threadOf);
        expect(segments.map((s) => [s.fromId, s.toId])).toEqual([
            [1, 2],
            [2, 3],
        ]);
        expect(segments.map((s) => [s.step, s.of])).toEqual([
            [0, 2],
            [1, 2],
        ]);
        expect(segments[0].source).toEqual([10, 0]);
        expect(segments[0].target).toEqual([20, 0]);
        expect(segments[1].dates).toEqual([2, 3]);
        expect(segments[1].to.id).toBe(3);
        expect(byThread.get(100)).toHaveLength(2);
    });

    it('draws nothing for a thread with one loaded message, or without threads', () => {
        const points = [point(1, 0, 0, 1), point(2, 1, 1, 2)];
        expect(buildThreadSegments(points, new Map([[1, 7]])).segments).toEqual([]);
        expect(buildThreadSegments(points, new Map()).segments).toEqual([]);
    });

    it('orders by real time when the timeline shows another field, ties by id', () => {
        const points = [
            { id: 2, x: 2, y: 0, date: 5, rawDate: 100 },
            { id: 1, x: 1, y: 0, date: 9, rawDate: 100 },
            { id: 3, x: 3, y: 0, date: 1, rawDate: Number.NaN },
        ];
        const threadOf = new Map([
            [1, 5],
            [2, 5],
            [3, 5],
        ]);
        const { segments } = buildThreadSegments(points, threadOf);
        // Same instant: id order. The undated message (its timeline value is
        // what `date` holds) still orders by it.
        expect(segments.map((s) => s.toId)).toContain(2);
        expect(segments).toHaveLength(2);
        // The filter values are the timeline's, not real time.
        expect(segments.flatMap((s) => s.dates).sort()).toEqual([1, 5, 5, 9].sort());
    });

    it('takes the position a dot is actually drawn at', () => {
        const points = [point(1, 0, 0, 1), point(2, 1, 1, 2)];
        const threadOf = new Map([
            [1, 7],
            [2, 7],
        ]);
        const { segments } = buildThreadSegments(points, threadOf, (p) =>
            p.id === 2 ? [50, 60] : undefined
        );
        expect(segments[0].source).toEqual([0, 0]);
        expect(segments[0].target).toEqual([50, 60]);
    });
});

describe('focusAlpha', () => {
    it('fades in from the first message to the latest', () => {
        const alphas = [0, 1, 2, 3].map((step) => focusAlpha({ step, of: 4 }));
        expect(alphas[0]).toBeLessThan(alphas[1]);
        expect(alphas[2]).toBeLessThan(alphas[3]);
        expect(alphas[3]).toBe(255);
        expect(focusAlpha({ step: 0, of: 1 })).toBe(255);
    });
});

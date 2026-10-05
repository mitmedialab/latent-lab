import { describe, it, expect } from 'vitest';

import { createFormattedData, getTimeAxisTimestamp } from '../data';
import Data from '@/types/Data';

const makePoint = (id: number, date: string): Data =>
    ({
        id,
        object_id: id,
        x: id,
        y: -id,
        dataset_id: 1,
        reducer_id: 1,
        date,
        title: `p${id}`,
        group: 'g',
        sisters: 0,
    }) as unknown as Data;

const identity = (v: number) => v;
const MAX_DATE = 1_000;

const format = (
    data: Data[],
    timelineMode: 'date' | 'id' | 'numeric',
    timelineValueMap: Map<number, number> | null
) =>
    createFormattedData(
        data,
        new Map(),
        new Map(),
        identity,
        identity,
        MAX_DATE,
        false,
        [],
        false,
        false,
        undefined,
        undefined,
        undefined,
        undefined,
        null,
        null,
        'light',
        'cluster',
        timelineMode,
        timelineValueMap
    );

const yearOf = (ts: number) =>
    Number.isFinite(ts) ? new Date(ts).getUTCFullYear() : null;

describe('createFormattedData + getTimeAxisTimestamp (ADR-075)', () => {
    const points = [
        makePoint(1, '2015-03-04'),
        makePoint(2, '2021-11-30'),
        makePoint(3, ''),
    ];

    it('keeps the raw Object.date beside a numeric timeline value', () => {
        // Viewer mapped the timeline to a numeric field (e.g. score).
        const scores = new Map([
            [1, 42],
            [2, 7],
        ]);
        const formatted = format(points, 'numeric', scores);

        // The slider filters against the mapped value (unmapped → max).
        expect(formatted.map((f) => f.date)).toEqual([42, 7, MAX_DATE]);

        // Read naively as a timestamp the mapped value collapses to 1970 —
        // the bug the semantic-axes time view had.
        expect(yearOf(formatted[0].date)).toBe(1970);

        // The time-axis consumers (year labels, trendline buckets) read
        // the real date instead; undated points are non-finite so the
        // trendline skips them.
        expect(formatted.map((f) => yearOf(getTimeAxisTimestamp(f)))).toEqual([
            2015,
            2021,
            null,
        ]);
    });

    it('uses Object.date for a custom date/year field too', () => {
        // A year column maps every point to Jan 1 of that year, which is
        // NOT the year the server positioned the point by.
        const years = new Map([
            [1, Date.UTC(1999, 0, 1)],
            [2, Date.UTC(2003, 0, 1)],
        ]);
        const formatted = format(points, 'date', years);

        expect(yearOf(formatted[0].date)).toBe(1999);
        expect(yearOf(getTimeAxisTimestamp(formatted[0]))).toBe(2015);
        expect(yearOf(getTimeAxisTimestamp(formatted[1]))).toBe(2021);
    });

    it('matches the slider value on the built-in date path', () => {
        const formatted = format(points, 'date', null);

        expect(formatted[0].date).toBe(Date.parse('2015-03-04'));
        expect(getTimeAxisTimestamp(formatted[0])).toBe(formatted[0].date);
        // Undated points still park on the slider max but carry no raw
        // date.
        expect(formatted[2].date).toBe(MAX_DATE);
        expect(Number.isNaN(getTimeAxisTimestamp(formatted[2]))).toBe(true);
    });

    it('falls back to the slider value when no rawDate is present', () => {
        // Legacy / generated-idea shaped points.
        expect(getTimeAxisTimestamp({ date: 123 })).toBe(123);
    });
});

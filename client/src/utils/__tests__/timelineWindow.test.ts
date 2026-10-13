import { describe, it, expect } from 'vitest';

import {
    addWindows,
    countPerWindow,
    getWindowRange,
    getWindowStart,
    getWindowStarts,
    MAX_TIMELINE_WINDOWS,
} from '../timeline';

const utc = (y: number, m: number, d: number, h = 0) => Date.UTC(y, m, d, h);
const local = (y: number, m: number, d: number, h = 0) =>
    new Date(y, m, d, h).getTime();

describe('getWindowStart', () => {
    it('aligns weeks to Monday 00:00 (UTC)', () => {
        // Wed 2025-10-08 15:00 → Mon 2025-10-06
        expect(getWindowStart(utc(2025, 9, 8, 15), 'week', true)).toBe(
            utc(2025, 9, 6)
        );
        // A Sunday belongs to the week that began the previous Monday.
        expect(getWindowStart(utc(2025, 9, 12, 23), 'week', true)).toBe(
            utc(2025, 9, 6)
        );
        // A Monday is its own week start.
        expect(getWindowStart(utc(2025, 9, 13), 'week', true)).toBe(
            utc(2025, 9, 13)
        );
    });

    it('aligns weeks across a month / year boundary', () => {
        // Thu 2026-01-01 → Mon 2025-12-29
        expect(getWindowStart(utc(2026, 0, 1), 'week', true)).toBe(
            utc(2025, 11, 29)
        );
    });

    it('aligns months to the 1st', () => {
        expect(getWindowStart(utc(2024, 1, 29, 8), 'month', true)).toBe(
            utc(2024, 1, 1)
        );
    });

    it('uses local wall-clock time when utc is false', () => {
        expect(getWindowStart(local(2025, 9, 8, 15), 'week')).toBe(
            local(2025, 9, 6)
        );
        expect(getWindowStart(local(2025, 9, 31, 23), 'month')).toBe(
            local(2025, 9, 1)
        );
    });
});

describe('addWindows / getWindowRange', () => {
    it('steps months by calendar, not by fixed milliseconds', () => {
        expect(addWindows(utc(2025, 0, 1), 'month', 1, true)).toBe(
            utc(2025, 1, 1)
        );
        expect(addWindows(utc(2025, 0, 1), 'month', 13, true)).toBe(
            utc(2026, 1, 1)
        );
        expect(addWindows(utc(2025, 0, 1), 'month', -1, true)).toBe(
            utc(2024, 11, 1)
        );
    });

    it('keeps local weeks on Monday midnight across a DST change', () => {
        // Whatever the runner's zone, a local week stays midnight-aligned.
        let start = local(2025, 2, 3);
        for (let i = 0; i < 40; i++) {
            start = addWindows(start, 'week', 1);
            const d = new Date(start);
            expect(d.getDay()).toBe(1);
            expect(d.getHours()).toBe(0);
        }
    });

    it('ends a window 1 ms before the next begins (inclusive filter)', () => {
        expect(getWindowRange(utc(2024, 1, 1), 'month', true)).toEqual({
            min: utc(2024, 1, 1),
            max: utc(2024, 2, 1) - 1,
        });
    });
});

describe('getWindowStarts', () => {
    it('lists every window overlapping the range', () => {
        const starts = getWindowStarts(
            { min: utc(2025, 0, 15), max: utc(2025, 3, 2) },
            'month',
            true
        );
        expect(starts).toEqual([
            utc(2025, 0, 1),
            utc(2025, 1, 1),
            utc(2025, 2, 1),
            utc(2025, 3, 1),
        ]);
    });

    it('caps a pathological span', () => {
        const starts = getWindowStarts(
            { min: utc(1, 0, 1), max: utc(2025, 0, 1) },
            'week',
            true
        );
        expect(starts.length).toBe(MAX_TIMELINE_WINDOWS);
    });
});

describe('countPerWindow', () => {
    const point = (id: number, date: string | null, placeholder = false) =>
        ({ id, object_id: id, date, placeholder }) as any;
    const starts = [utc(2025, 0, 1), utc(2025, 1, 1), utc(2025, 2, 1)];

    it('buckets dated items and skips undated ones and placeholders', () => {
        const data = [
            point(1, '2025-01-05'),
            point(2, '2025-01-31T23:59:59Z'),
            point(3, '2025-03-10'),
            point(4, null),
            point(5, ''),
            point(6, '2025-02-02', true),
        ];
        expect(countPerWindow(data, starts)).toEqual([2, 0, 1]);
    });

    it('uses a custom field value map, ignoring unmapped items', () => {
        const data = [point(1, null), point(2, null), point(3, '2025-01-01')];
        const valueMap = new Map([
            [1, utc(2025, 1, 14)],
            [2, utc(2025, 1, 15)],
        ]);
        expect(countPerWindow(data, starts, valueMap)).toEqual([0, 2, 0]);
    });

    it('returns an empty list for no windows', () => {
        expect(countPerWindow([point(1, '2025-01-01')], [])).toEqual([]);
    });
});

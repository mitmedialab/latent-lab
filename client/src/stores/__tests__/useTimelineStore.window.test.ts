import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

import { useTimelineStore } from '../useTimelineStore';

// Built-in Object.date path → local-time windows.
const local = (y: number, m: number, d: number, h = 0) =>
    new Date(y, m, d, h).getTime();
const iso = (y: number, m: number, d: number) =>
    new Date(y, m, d, 12).toISOString();

const makePoint = (id: number, date: string | null) => ({
    id,
    object_id: id,
    x: 0,
    y: 0,
    dataset_id: 1,
    reducer_id: 1,
    date,
    title: `point-${id}`,
    group: 'g',
    sisters: 0,
});

// Wed 2025-01-15 … Tue 2025-04-01 (local noon).
const points = [
    makePoint(1, iso(2025, 0, 15)),
    makePoint(2, iso(2025, 1, 10)),
    makePoint(3, iso(2025, 3, 1)),
];

const state = () => useTimelineStore.getState();

describe('useTimelineStore fixed-width windows', () => {
    beforeEach(() => {
        state().resetTimeline();
        state().initializeTimeline(points);
    });

    afterEach(() => {
        state().stopAutoplay();
        vi.useRealTimers();
    });

    it('defaults to the free range', () => {
        expect(state().windowSize).toBe('free');
        expect(state().timelineRange).toEqual(state().minMaxYears);
    });

    it('opens a month window on the month holding the range start', () => {
        state().setWindowSize('month');
        expect(state().windowSize).toBe('month');
        expect(state().timelineRange).toEqual({
            min: local(2025, 0, 1),
            max: local(2025, 1, 1) - 1,
        });
    });

    it('opens a week window on the Monday of the range start', () => {
        state().setWindowSize('week');
        expect(state().timelineRange).toEqual({
            min: local(2025, 0, 13),
            max: local(2025, 0, 20) - 1,
        });
    });

    it('clamps a jump past either end to the first / last window', () => {
        state().setWindowSize('month');
        state().setWindowAt(local(2030, 0, 1));
        expect(state().timelineRange?.min).toBe(local(2025, 3, 1));
        state().setWindowAt(local(2020, 0, 1));
        expect(state().timelineRange?.min).toBe(local(2025, 0, 1));
    });

    it('jumps to the window containing a timestamp', () => {
        state().setWindowSize('month');
        state().setWindowAt(local(2025, 2, 20));
        expect(state().timelineRange?.min).toBe(local(2025, 2, 1));
    });

    it('returns to the full range when switched back to free', () => {
        state().setWindowSize('week');
        state().setWindowSize('free');
        expect(state().timelineRange).toEqual(state().minMaxYears);
    });

    it('keeps the current window when the data re-initialises mid-stream', () => {
        state().setWindowSize('month');
        state().setWindowAt(local(2025, 1, 10));
        state().initializeTimeline([...points, makePoint(4, iso(2025, 5, 1))]);
        expect(state().windowSize).toBe('month');
        expect(state().timelineRange?.min).toBe(local(2025, 1, 1));
        expect(state().minMaxYears?.max).toBeGreaterThan(local(2025, 5, 1));
    });

    it('drops to free when the timeline is no longer date-driven', () => {
        state().setWindowSize('month');
        // No dates → id mode.
        state().initializeTimeline([makePoint(1, null), makePoint(2, null)]);
        expect(state().timelineMode).toBe('id');
        expect(state().windowSize).toBe('free');
    });

    it('ignores window mode outside date mode', () => {
        state().initializeTimeline([makePoint(1, null), makePoint(2, null)]);
        state().setWindowSize('week');
        expect(state().windowSize).toBe('free');
    });

    it('autoplay slides the window and wraps to the first one', () => {
        vi.useFakeTimers();
        state().setWindowSize('month');
        state().startAutoplay(100, 1, state().minMaxYears!);
        const seen: number[] = [];
        for (let i = 0; i < 4; i++) {
            vi.advanceTimersByTime(100);
            seen.push(state().timelineRange!.min);
        }
        expect(seen).toEqual([
            local(2025, 1, 1),
            local(2025, 2, 1),
            local(2025, 3, 1),
            local(2025, 0, 1),
        ]);
        // The window keeps its width while playing.
        const r = state().timelineRange!;
        expect(r.max).toBe(local(2025, 1, 1) - 1);
    });

    it('autoplay cycles only through the windows it is given', () => {
        vi.useFakeTimers();
        state().setWindowSize('month');
        // Jan and Apr hold items; Feb / Mar are skipped.
        state().startAutoplay(100, 1, state().minMaxYears!, [
            local(2025, 0, 1),
            local(2025, 3, 1),
        ]);
        const seen: number[] = [];
        for (let i = 0; i < 3; i++) {
            vi.advanceTimersByTime(100);
            seen.push(state().timelineRange!.min);
        }
        expect(seen).toEqual([
            local(2025, 3, 1),
            local(2025, 0, 1),
            local(2025, 3, 1),
        ]);
    });

    it('resetTimeline returns to the free range', () => {
        state().setWindowSize('month');
        state().resetTimeline();
        expect(state().windowSize).toBe('free');
    });
});

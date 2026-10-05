import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

import { useTimelineStore } from '../useTimelineStore';
import { AutoplayScale } from '@/types/AutoplayScale';
import { ResolvedTimelineField } from '@/utils/timeline';

const makePoint = (id: number, date: string | null = null) => ({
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

const numericField = (
    entries: Array<[number, number]>
): ResolvedTimelineField => {
    const values = entries.map(([, v]) => v);
    return {
        name: 'score',
        kind: 'number',
        mode: 'numeric',
        valueMap: new Map(entries),
        min: Math.min(...values),
        max: Math.max(...values),
        count: entries.length,
        total: entries.length,
        allIntegers: values.every((v) => Number.isInteger(v)),
        step: 0.25,
        autoplayStep: 2.5,
    };
};

const yearField = (entries: Array<[number, number]>): ResolvedTimelineField => {
    const values = entries.map(([, y]) => Date.UTC(y, 0, 1));
    return {
        name: 'year',
        kind: 'year',
        mode: 'date',
        valueMap: new Map(entries.map(([id, y]) => [id, Date.UTC(y, 0, 1)])),
        min: Math.min(...values),
        max: Math.max(...values),
        count: entries.length,
        total: entries.length,
        allIntegers: true,
        step: 1,
        autoplayStep: 1,
    };
};

describe('useTimelineStore timeline field selection', () => {
    beforeEach(() => {
        useTimelineStore.getState().resetTimeline();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('applies a dataset default when nothing was chosen', () => {
        useTimelineStore.getState().setTimelineField('year', 'default');
        expect(useTimelineStore.getState().timelineField).toBe('year');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('default');
    });

    it('lets a user choice override the default but not vice versa', () => {
        const store = useTimelineStore.getState();
        store.setTimelineField('year', 'default');
        store.setTimelineField('score', 'user');
        expect(useTimelineStore.getState().timelineField).toBe('score');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');

        // A later default (e.g. the dataset record re-rendering) is ignored.
        store.setTimelineField('year', 'default');
        expect(useTimelineStore.getState().timelineField).toBe('score');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');

        // A user may pick the built-in Date explicitly.
        store.setTimelineField(null, 'user');
        expect(useTimelineStore.getState().timelineField).toBeNull();
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');
        store.setTimelineField('year', 'default');
        expect(useTimelineStore.getState().timelineField).toBeNull();
    });

    it('is a no-op when the selection is unchanged and promotes source otherwise', () => {
        const store = useTimelineStore.getState();
        store.setTimelineField('year', 'default');
        const before = useTimelineStore.getState();
        store.setTimelineField('year', 'default');
        expect(useTimelineStore.getState()).toBe(before);

        // Same name chosen explicitly: only the source flips to 'user'.
        store.setTimelineField('year', 'user');
        expect(useTimelineStore.getState().timelineField).toBe('year');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');
    });

    it("applies a new dataset's default even after a user choice on the previous one", () => {
        const store = useTimelineStore.getState();
        store.setTimelineField('year', 'default', 1);
        store.setTimelineField('score', 'user');
        // The same dataset re-rendering: the viewer's choice stands.
        store.setTimelineField('year', 'default', 1);
        expect(useTimelineStore.getState().timelineField).toBe('score');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');

        // Another dataset (in-place navigation, no unmount): its own
        // persisted default applies and the source resets.
        store.setTimelineField('published', 'default', 2);
        expect(useTimelineStore.getState().timelineField).toBe('published');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('default');
        expect(useTimelineStore.getState().timelineFieldDatasetId).toBe(2);

        // ...including a dataset with no persisted field at all.
        store.setTimelineField('x', 'user');
        store.setTimelineField(null, 'default', 3);
        expect(useTimelineStore.getState().timelineField).toBeNull();
        expect(useTimelineStore.getState().timelineFieldSource).toBe('default');

        // A default without a dataset id keeps the plain precedence rule.
        store.setTimelineField('x', 'user');
        store.setTimelineField('year', 'default');
        expect(useTimelineStore.getState().timelineField).toBe('x');
    });

    it('treats an empty string like the built-in selection', () => {
        useTimelineStore.getState().setTimelineField('', 'user');
        expect(useTimelineStore.getState().timelineField).toBeNull();
    });

    it('stops a running autoplay when the field actually changes', () => {
        vi.useFakeTimers();
        const store = useTimelineStore.getState();
        store.setTimelineRange({ min: 0, max: 10 });
        store.startAutoplay(100, 1, { min: 0, max: 10 });
        expect(useTimelineStore.getState().autoplayTriggered).toBe(true);
        store.setTimelineField('score', 'user');
        expect(useTimelineStore.getState().autoplayTriggered).toBe(false);
        expect(useTimelineStore.getState().intervalId).toBeUndefined();
    });
});

describe('useTimelineStore.setTimelineFieldData', () => {
    beforeEach(() => {
        useTimelineStore.getState().resetTimeline();
    });

    it('populates the value map, step and autoplay step from the field', () => {
        const field = numericField([
            [1, 1],
            [2, 5],
        ]);
        useTimelineStore.getState().setTimelineFieldData(field);
        const state = useTimelineStore.getState();
        expect(state.timelineFieldData).toBe(field);
        expect(state.timelineValueMap).toBe(field.valueMap);
        expect(state.timelineStep).toBe(0.25);
        expect(state.timelineAutoplayStep).toBe(2.5);
    });

    it('clears back to the built-in defaults with null', () => {
        useTimelineStore.getState().setTimelineFieldData(
            numericField([
                [1, 1],
                [2, 5],
            ])
        );
        useTimelineStore.getState().setTimelineFieldData(null);
        const state = useTimelineStore.getState();
        expect(state.timelineFieldData).toBeNull();
        expect(state.timelineValueMap).toBeNull();
        expect(state.timelineStep).toBe(1);
        expect(state.timelineAutoplayStep).toBe(1);
    });
});

describe('useTimelineStore.initializeTimeline', () => {
    beforeEach(() => {
        useTimelineStore.getState().resetTimeline();
    });

    it('sizes a numeric field over the loaded points only', () => {
        useTimelineStore.getState().setTimelineFieldData(
            numericField([
                [1, 10],
                [2, 20],
                [3, 30],
                [4, 40],
            ])
        );
        useTimelineStore
            .getState()
            .initializeTimeline([
                makePoint(1, '2020-01-01'),
                makePoint(2, '2021-01-01'),
                makePoint(3),
            ]);
        const state = useTimelineStore.getState();
        expect(state.timelineMode).toBe('numeric');
        expect(state.minMaxYears).toEqual({ min: 10, max: 30 });
        expect(state.timelineRange).toEqual({ min: 10, max: 30 });
        expect(state.autoplayScale).toBeUndefined();
    });

    it('treats a year field as a date axis with an autoplay scale', () => {
        useTimelineStore.getState().setTimelineFieldData(
            yearField([
                [1, 1990],
                [2, 2020],
            ])
        );
        useTimelineStore
            .getState()
            .initializeTimeline([makePoint(1), makePoint(2)]);
        const state = useTimelineStore.getState();
        expect(state.timelineMode).toBe('date');
        expect(state.minMaxYears).toEqual({
            min: Date.UTC(1990, 0, 1),
            max: Date.UTC(2020, 0, 1),
        });
        expect(state.autoplayScale).toBe(AutoplayScale.Year);
    });

    it('falls back to the legacy date path when too few points map', () => {
        useTimelineStore.getState().setTimelineFieldData(
            numericField([
                [1, 10],
                [2, 20],
            ])
        );
        // Only object 1 is loaded → one mapped value → legacy path.
        useTimelineStore
            .getState()
            .initializeTimeline([
                makePoint(1, '2020-01-01'),
                makePoint(7, '2022-01-01'),
            ]);
        const state = useTimelineStore.getState();
        expect(state.timelineMode).toBe('date');
        expect(state.minMaxYears).toEqual({
            min: Date.parse('2020-01-01'),
            max: Date.parse('2022-01-01'),
        });
    });

    it('falls back to id mode when no points map and none carry dates', () => {
        useTimelineStore.getState().setTimelineFieldData(
            numericField([
                [100, 1],
                [101, 2],
            ])
        );
        useTimelineStore
            .getState()
            .initializeTimeline([makePoint(1), makePoint(2), makePoint(3)]);
        const state = useTimelineStore.getState();
        expect(state.timelineMode).toBe('id');
        expect(state.minMaxYears).toEqual({ min: 1, max: 3 });
    });

    it('uses the legacy path when no field is set', () => {
        useTimelineStore
            .getState()
            .initializeTimeline([
                makePoint(1, '2020-01-01'),
                makePoint(2, '2021-01-01'),
            ]);
        expect(useTimelineStore.getState().timelineMode).toBe('date');
        expect(useTimelineStore.getState().minMaxYears).toEqual({
            min: Date.parse('2020-01-01'),
            max: Date.parse('2021-01-01'),
        });
    });
});

describe('useTimelineStore.resetTimeline', () => {
    it('clears every piece of field state', () => {
        const store = useTimelineStore.getState();
        store.setTimelineField('score', 'user');
        store.setTimelineFieldData(
            numericField([
                [1, 1],
                [2, 2],
            ])
        );
        store.initializeTimeline([makePoint(1), makePoint(2)]);
        expect(useTimelineStore.getState().timelineMode).toBe('numeric');

        store.resetTimeline();
        const state = useTimelineStore.getState();
        expect(state.timelineField).toBeNull();
        expect(state.timelineFieldSource).toBe('default');
        expect(state.timelineFieldData).toBeNull();
        expect(state.timelineValueMap).toBeNull();
        expect(state.timelineStep).toBe(1);
        expect(state.timelineAutoplayStep).toBe(1);
        expect(state.timelineMode).toBe('date');
        expect(state.timelineRange).toBeUndefined();
        expect(state.minMaxYears).toBeUndefined();
    });
});

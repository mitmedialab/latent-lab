import { create } from 'zustand';
import Range from '@/types/Range';
import { AutoplayScale } from '@/types/AutoplayScale';
import {
    addWindows,
    getMappedRange,
    getTimelineRange,
    getWindowRange,
    getWindowStart,
    ResolvedTimelineField,
    TimelineMode,
    TimelineWindow,
} from '@/utils/timeline';

export type TimelineFieldSource = 'default' | 'user';

interface TimelineState {
    // Timeline states
    timelineRange: Range | undefined;
    minMaxYears: Range | undefined;
    timelineMode: TimelineMode;

    // ADR-075: which metadata field drives the slider (null = built-in
    // Object.date). `timelineFieldSource` records whether the selection
    // came from the dataset's persisted settings ('default') or from an
    // explicit viewer choice ('user'); a default never overrides a user.
    timelineField: string | null;
    timelineFieldSource: TimelineFieldSource;
    // Dataset the current default was applied for. A default for a
    // different dataset always applies (in-place navigation between two
    // datasets must not carry the previous viewer choice over).
    timelineFieldDatasetId: number | null;
    // Resolved field (object_id → slider value + range/step metadata), or
    // null when the built-in path is active / the field is not eligible.
    timelineFieldData: ResolvedTimelineField | null;
    timelineValueMap: Map<number, number> | null;
    // Slider step and per-tick autoplay advance in slider units (1 for
    // the built-in date/id paths; derived from the field otherwise).
    timelineStep: number;
    timelineAutoplayStep: number;

    // Autoplay states
    intervalId: ReturnType<typeof setTimeout> | undefined;
    autoplayTriggered: boolean;
    autoplayScale: AutoplayScale | undefined;

    // Time window for semantic axes
    timeWindow: 'years' | 'months';

    // Fixed-width window: 'free' is the two-thumb range; 'week' / 'month'
    // pin the range to one calendar week / month that the viewer steps
    // through. Date mode only.
    windowSize: TimelineWindow;
}

interface TimelineStore extends TimelineState {
    // Timeline actions
    setTimelineRange: (range: Range | undefined) => void;
    setMinMaxYears: (range: Range | undefined) => void;
    setTimelineMode: (mode: TimelineMode) => void;

    // Timeline field actions (ADR-075)
    setTimelineField: (
        name: string | null,
        source: TimelineFieldSource,
        datasetId?: number
    ) => void;
    setTimelineFieldData: (data: ResolvedTimelineField | null) => void;

    // Autoplay actions
    setIntervalId: (id: ReturnType<typeof setTimeout> | undefined) => void;
    setAutoplayTriggered: (triggered: boolean) => void;
    setAutoplayScale: (scale: AutoplayScale | undefined) => void;
    setTimeWindow: (window: 'years' | 'months') => void;

    // Fixed-width window actions
    setWindowSize: (size: TimelineWindow) => void;
    // Jump to the window containing `ms`, clamped to the data's range.
    setWindowAt: (ms: number) => void;

    // Utility methods
    // In window mode `step` is ignored; `windowStarts` (ascending) lists
    // the windows to cycle through — the caller passes only those holding
    // data so playback skips empty stretches. Omitted = every window.
    startAutoplay: (
        interval: number,
        step: number,
        maxRange: Range,
        windowStarts?: readonly number[]
    ) => void;
    stopAutoplay: () => void;
    calculateAutoplayScale: (maxRange: Range | undefined) => AutoplayScale;
    initializeTimeline: (dataPoints: any[]) => void;
    resetTimeline: () => void;
    updateTimelineToFullRange: () => void;
}

// A resolved custom field pins its values to UTC; the built-in date path
// is local time (same rule the slider labels follow).
const isUtc = (state: TimelineState) => state.timelineFieldData != null;

// The window containing `ms`, with `ms` first clamped into the data range
// so stepping past either end parks on the first / last window.
const clampWindow = (
    ms: number,
    size: Exclude<TimelineWindow, 'free'>,
    range: Range,
    utc: boolean
): Range => {
    const clamped = Math.min(Math.max(ms, range.min), range.max);
    return getWindowRange(getWindowStart(clamped, size, utc), size, utc);
};

// initializeTimeline re-runs on every throttled data commit while a map
// streams in. In window mode it must not snap the slider back to the full
// range: keep the viewer's current window (re-clamped to the possibly
// wider range), or drop to 'free' when the mode is no longer a date.
const keepWindow = (
    state: TimelineState,
    range: Range,
    mode: TimelineMode
): Partial<TimelineState> => {
    const { windowSize, timelineRange } = state;
    if (windowSize === 'free') return {};
    if (mode !== 'date') return { windowSize: 'free' };
    return {
        timelineRange: clampWindow(
            timelineRange?.min ?? range.min,
            windowSize,
            range,
            isUtc(state)
        ),
    };
};

export const useTimelineStore = create<TimelineStore>((set, get) => ({
    // Initial state
    timelineRange: undefined,
    minMaxYears: undefined,
    timelineMode: 'date',
    timelineField: null,
    timelineFieldSource: 'default',
    timelineFieldDatasetId: null,
    timelineFieldData: null,
    timelineValueMap: null,
    timelineStep: 1,
    timelineAutoplayStep: 1,
    intervalId: undefined,
    autoplayTriggered: false,
    autoplayScale: undefined,
    timeWindow: 'years',
    windowSize: 'free',

    // Timeline actions
    setTimelineRange: (range) => set({ timelineRange: range }),
    setMinMaxYears: (range) => set({ minMaxYears: range }),
    setTimelineMode: (mode) => set({ timelineMode: mode }),

    // Timeline field actions
    setTimelineField: (name, source, datasetId) => {
        const {
            timelineField,
            timelineFieldSource,
            timelineFieldDatasetId,
            stopAutoplay,
        } = get();
        const nextName = name || null;
        // A default is scoped to its dataset: the first default seen for a
        // new dataset id always applies, so a viewer's choice on the
        // previous dataset never leaks into this one (the unmount cleanup
        // normally resets the store, but in-place navigation between two
        // dataset routes need not unmount the map).
        if (
            source === 'default' &&
            datasetId !== undefined &&
            datasetId !== timelineFieldDatasetId
        ) {
            if (nextName !== timelineField) stopAutoplay();
            set({
                timelineField: nextName,
                timelineFieldSource: 'default',
                timelineFieldDatasetId: datasetId,
            });
            return;
        }
        // Within a dataset, a default never clobbers an explicit viewer
        // choice.
        if (source === 'default' && timelineFieldSource === 'user') return;
        if (nextName === timelineField) {
            if (source !== timelineFieldSource) {
                set({ timelineFieldSource: source });
            }
            return;
        }
        // The running interval captured the previous field's range/step;
        // it would keep scrubbing the wrong axis.
        stopAutoplay();
        set({ timelineField: nextName, timelineFieldSource: source });
    },

    setTimelineFieldData: (data) =>
        set({
            timelineFieldData: data,
            timelineValueMap: data ? data.valueMap : null,
            timelineStep: data ? data.step : 1,
            timelineAutoplayStep: data ? data.autoplayStep : 1,
        }),

    // Autoplay actions
    setIntervalId: (id) => set({ intervalId: id }),
    setAutoplayTriggered: (triggered) => set({ autoplayTriggered: triggered }),
    setAutoplayScale: (scale) => set({ autoplayScale: scale }),
    setTimeWindow: (window) => set({ timeWindow: window }),

    // Fixed-width window actions
    setWindowSize: (size) => {
        const { windowSize, timelineMode, minMaxYears, timelineRange } = get();
        if (size === windowSize) return;
        // The running interval captured the old step / loop shape.
        get().stopAutoplay();
        if (size === 'free') {
            set({ windowSize: 'free', timelineRange: minMaxYears });
            return;
        }
        if (timelineMode !== 'date' || !minMaxYears) return;
        // Open on the window holding the current range's start, so
        // switching from a narrowed free range keeps the viewer's place.
        const anchor = timelineRange?.min ?? minMaxYears.min;
        set({
            windowSize: size,
            timelineRange: clampWindow(anchor, size, minMaxYears, isUtc(get())),
        });
    },

    setWindowAt: (ms) => {
        const { windowSize, minMaxYears } = get();
        if (windowSize === 'free' || !minMaxYears) return;
        set({
            timelineRange: clampWindow(ms, windowSize, minMaxYears, isUtc(get())),
        });
    },

    // Utility methods
    startAutoplay: (
        interval: number,
        step: number,
        maxRange: Range,
        windowStarts?: readonly number[]
    ) => {
        const { timelineRange, intervalId: currentIntervalId } = get();

        // Stop any existing autoplay
        if (currentIntervalId) {
            clearInterval(currentIntervalId);
        }

        const { windowSize, minMaxYears } = get();
        if (windowSize !== 'free' && timelineRange && minMaxYears) {
            // Window mode slides the fixed window forward one window per
            // tick and wraps to the first window after the last.
            const utc = isUtc(get());
            const first = getWindowStart(minMaxYears.min, windowSize, utc);
            const last = getWindowStart(minMaxYears.max, windowSize, utc);
            let start = getWindowStart(timelineRange.min, windowSize, utc);
            const next = (from: number): number => {
                if (windowStarts && windowStarts.length > 0) {
                    const i = windowStarts.findIndex((s) => s > from);
                    return windowStarts[i === -1 ? 0 : i];
                }
                return from >= last
                    ? first
                    : addWindows(from, windowSize, 1, utc);
            };
            const newIntervalId = setInterval(() => {
                start = next(start);
                set({ timelineRange: getWindowRange(start, windowSize, utc) });
            }, interval);
            set({ intervalId: newIntervalId, autoplayTriggered: true });
            return;
        }

        if (timelineRange && maxRange) {
            const loopMin = timelineRange.min;
            const loopMax = maxRange.max;
            let position = timelineRange.max;

            const newIntervalId = setInterval(() => {
                if (position >= loopMax) {
                    position = loopMin;
                } else {
                    position += step;
                }
                const newRange: Range = {
                    min: loopMin,
                    max: Math.min(position, loopMax),
                };
                set({ timelineRange: newRange });
            }, interval);

            set({ intervalId: newIntervalId, autoplayTriggered: true });
        }
    },

    stopAutoplay: () => {
        const { intervalId } = get();
        if (intervalId) {
            clearInterval(intervalId);
        }
        set({ intervalId: undefined, autoplayTriggered: false });
    },

    calculateAutoplayScale: (maxRange: Range | undefined): AutoplayScale => {
        if (maxRange === undefined) {
            return AutoplayScale.Year;
        }
        const timespan = maxRange.max - maxRange.min;
        const timespanSeconds = timespan / 1000;
        const timespanMinutes = timespanSeconds / 60;
        const timespanHours = timespanMinutes / 60;
        const timespanDays = timespanHours / 24;
        const timespanYears = timespanDays / 365;

        if (timespanYears < 0.001) {
            return AutoplayScale.Minute;
        } else if (timespanYears < 0.1) {
            return AutoplayScale.Hour;
        } else if (timespanYears < 0.33) {
            return AutoplayScale.Day;
        } else if (timespanYears < 2) {
            return AutoplayScale.Week;
        } else if (timespanYears < 10) {
            return AutoplayScale.Month;
        }
        return AutoplayScale.Year;
    },

    initializeTimeline: (dataPoints: any[]) => {
        const { timelineFieldData } = get();

        // ADR-075: a resolved custom field sizes the slider from the loaded
        // points' mapped values. If too few of them map (e.g. an overlay
        // dataset without that column) fall through to the legacy path.
        if (timelineFieldData) {
            const mapped = getMappedRange(
                dataPoints,
                timelineFieldData.valueMap
            );
            if (mapped) {
                const autoplayScale =
                    timelineFieldData.mode === 'date'
                        ? get().calculateAutoplayScale(mapped)
                        : undefined;
                set({
                    timelineRange: mapped,
                    minMaxYears: mapped,
                    timelineMode: timelineFieldData.mode,
                    autoplayScale,
                    ...keepWindow(get(), mapped, timelineFieldData.mode),
                });
                return;
            }
        }

        const result = getTimelineRange(dataPoints);
        if (!result) {
            set({
                timelineRange: undefined,
                minMaxYears: undefined,
                timelineMode: 'date',
                autoplayScale: undefined,
                windowSize: 'free',
            });
            return;
        }

        const autoplayScale =
            result.mode === 'date'
                ? get().calculateAutoplayScale(result.range)
                : undefined;

        set({
            timelineRange: result.range,
            minMaxYears: result.range,
            timelineMode: result.mode,
            autoplayScale,
            ...keepWindow(get(), result.range, result.mode),
        });
    },

    resetTimeline: () => {
        const { intervalId } = get();
        if (intervalId) {
            clearInterval(intervalId);
        }
        set({
            timelineRange: undefined,
            minMaxYears: undefined,
            timelineMode: 'date',
            timelineField: null,
            timelineFieldSource: 'default',
            timelineFieldDatasetId: null,
            timelineFieldData: null,
            timelineValueMap: null,
            timelineStep: 1,
            timelineAutoplayStep: 1,
            intervalId: undefined,
            autoplayTriggered: false,
            autoplayScale: undefined,
            timeWindow: 'years',
            windowSize: 'free',
        });
    },

    updateTimelineToFullRange: () => {
        const { minMaxYears } = get();
        set({ timelineRange: minMaxYears });
    },
}));

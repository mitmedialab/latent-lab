import Data from '@/types/Data';
import Range from '@/types/Range';

// ADR-075: the timeline slider can be driven by the built-in Object.date
// column ('date'), by row order when no dates exist ('id'), or by a
// viewer-selected metadata field which is either date-like ('date') or a
// plain number ('numeric').
export type TimelineMode = 'date' | 'id' | 'numeric';

// How a metadata field's values were interpreted for the timeline:
//   date   — strings parsed as dates (slider value = epoch ms)
//   year   — integer column whose values are all calendar years in
//            [1000, 3000) (slider value = epoch ms of Jan 1 UTC)
//   number — any other numeric column (slider value = the number itself)
export type TimelineFieldKind = 'date' | 'year' | 'number';

export interface TimelineRange {
    range: Range;
    mode: TimelineMode;
}

// Minimal shape of one entry of `GET /dataset/slug/{slug}/metadata`. The
// map loads the SUMMARY view first (`?fields=summary`: no `values`, but
// `count`, numeric `min`/`max`/`all_integers` and a `sample` of values) and
// a field's `values` only once something needs them (useMetadataFields).
export interface MetadataFieldLike {
    name: string;
    is_numeric?: boolean;
    is_categorical?: boolean;
    values?: Array<{ object_id: number; value: string | number }>;
    // Summary view only:
    count?: number;
    min?: number;
    max?: number;
    all_integers?: boolean;
    sample?: Array<string | number>;
    // Categorical fields: `unique_values` is capped server-side
    // (MAX_UNIQUE_VALUES); these carry the true distinct count and whether
    // the cap applied.
    unique_values?: string[];
    unique_count?: number;
    unique_values_truncated?: boolean;
}

// Values actually loaded for this field.
export const hasFieldValues = (field: MetadataFieldLike | undefined): boolean =>
    !!field && Array.isArray(field.values) && field.values.length > 0;

// Usable values the field has server-side (loaded or not).
export const fieldValueCount = (field: MetadataFieldLike | undefined): number => {
    if (!field) return 0;
    if (Array.isArray(field.values) && field.values.length > 0) return field.values.length;
    return typeof field.count === 'number' ? field.count : 0;
};

// The field exists and has values server-side, but they have not been
// loaded into this client yet.
export const isFieldPending = (field: MetadataFieldLike | undefined): boolean =>
    !!field && !hasFieldValues(field) && fieldValueCount(field) > 0;

export interface ResolvedTimelineField {
    name: string;
    kind: TimelineFieldKind;
    mode: 'date' | 'numeric';
    // object_id → slider value. Objects whose value could not be mapped
    // are absent and fall back to the timeline's max, like undated points.
    valueMap: Map<number, number>;
    min: number;
    max: number;
    // Mapped values / candidate (non-empty) values.
    count: number;
    total: number;
    allIntegers: boolean;
    // Slider step and per-tick autoplay advance in slider units.
    step: number;
    autoplayStep: number;
}

// Result of the pure classification heuristic: everything a resolved
// field carries except its name and object map, plus the per-index slider
// value for every input value (NaN where the value could not be mapped).
export type ClassifiedTimelineValues = Omit<
    ResolvedTimelineField,
    'name' | 'valueMap'
> & { indexValues: number[] };

export interface TimelineFieldOption {
    // null = the built-in Date column.
    name: string | null;
    label: string;
    builtin: boolean;
    eligible: boolean;
    reason?: string;
    kind?: TimelineFieldKind;
    mode?: TimelineMode;
    min?: number;
    max?: number;
    count: number;
    total: number;
    // Classified from the summary's value sample rather than the full
    // column (values not loaded yet): the range and count are estimates,
    // resolved exactly once the field is selected and its values arrive.
    approx?: boolean;
}

export const BUILTIN_TIMELINE_LABEL = 'Date (built-in)';

export const TIMELINE_REASON_NOT_DATES = 'values are not dates';
export const TIMELINE_REASON_ONE_VALUE = 'only one value';
export const TIMELINE_REASON_NO_VALUES = 'no values';
export const TIMELINE_REASON_NO_DATES = 'no dates';

// Year heuristic bounds (half-open) and the minimum fraction of a string
// field's non-empty values that must parse as dates. Mirrored verbatim by
// the server-side classifier — keep in sync.
const YEAR_MIN = 1000;
const YEAR_MAX = 3000;
const DATE_PARSE_RATIO = 0.8;

export const getYearFromString = (dateStr: string) => {
    if (typeof dateStr == 'number') {
        return dateStr;
    }
    return Date.parse(dateStr);
};

function getMax(arr: number[]) {
    let len = arr.length;
    let max = -Infinity;

    while (len--) {
        max = arr[len] > max ? arr[len] : max;
    }
    return max;
}

function getMin(arr: number[]) {
    let len = arr.length;
    let min = Infinity;

    while (len--) {
        min = arr[len] < min ? arr[len] : min;
    }
    return min;
}

export const getMinMaxYears = (data: Data[]): Range | undefined => {
    const years = data
        .map((item) => getYearFromString(item.date ?? ''))
        .filter((year) => !Number.isNaN(year));
    if (years.length > 0) {
        return { min: getMin(years), max: getMax(years) };
    }
    return undefined;
};

// Falls back to row-id ordering when no valid dates are present, so the
// timeline slider stays useful for structured CSV uploads that don't
// carry a date column.
export const getTimelineRange = (data: Data[]): TimelineRange | undefined => {
    const dateRange = getMinMaxYears(data);
    if (dateRange) {
        return { range: dateRange, mode: 'date' };
    }

    const ids = data
        .map((item) => Number(item.object_id))
        .filter((n) => Number.isFinite(n));
    if (ids.length > 1) {
        const min = getMin(ids);
        const max = getMax(ids);
        if (max > min) {
            return { range: { min, max }, mode: 'id' };
        }
    }
    return undefined;
};

// ISO date-times WITHOUT an offset are interpreted as local time by
// Date.parse but as UTC by the server's dateutil path. Pin them to UTC so
// both classifiers agree on the epoch value (date-only ISO strings are
// already UTC per the ECMAScript spec).
const NAIVE_ISO_DATETIME =
    /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

export const parseTimelineDate = (value: string): number => {
    const text = value.trim();
    if (NAIVE_ISO_DATETIME.test(text)) {
        return Date.parse(text.replace(' ', 'T') + 'Z');
    }
    return Date.parse(text);
};

const isEmptyValue = (value: unknown): boolean =>
    value === null ||
    value === undefined ||
    (typeof value === 'string' && value.trim() === '');

const yearToEpochMs = (year: number): number => Date.UTC(year, 0, 1);

type ClassificationFailure = {
    result: null;
    reason: string;
    count: number;
    total: number;
};

type ClassificationSuccess = {
    result: ClassifiedTimelineValues;
    reason?: undefined;
    count: number;
    total: number;
};

// Pure heuristic shared with the server (tests/fixtures/
// timeline_field_cases.json drives both). Numeric fields whose finite
// values are all integer calendar years become 'year'; other numeric
// fields are 'number'; string fields are 'date' when at least 80% of the
// non-empty values parse. A field is eligible only with ≥2 mapped values
// and max > min.
export function classifyTimelineValuesWithReason(
    values: Array<string | number>,
    isNumeric: boolean
): ClassificationSuccess | ClassificationFailure {
    const indexValues: number[] = new Array(values.length).fill(NaN);
    let total = 0;
    let count = 0;

    if (isNumeric) {
        let allYears = true;
        let allIntegers = true;
        for (let i = 0; i < values.length; i++) {
            const raw = values[i];
            if (isEmptyValue(raw)) continue;
            const num = Number(raw);
            if (!Number.isFinite(num)) continue;
            total++;
            count++;
            indexValues[i] = num;
            if (!Number.isInteger(num)) {
                allIntegers = false;
                allYears = false;
            } else if (num < YEAR_MIN || num >= YEAR_MAX) {
                allYears = false;
            }
        }
        if (total === 0) {
            return {
                result: null,
                reason: TIMELINE_REASON_NO_VALUES,
                count,
                total,
            };
        }
        const mapped = indexValues.filter((v) => Number.isFinite(v));
        const min = getMin(mapped);
        const max = getMax(mapped);
        if (count < 2 || !(max > min)) {
            return {
                result: null,
                reason: TIMELINE_REASON_ONE_VALUE,
                count,
                total,
            };
        }
        if (allYears) {
            for (let i = 0; i < indexValues.length; i++) {
                if (Number.isFinite(indexValues[i])) {
                    indexValues[i] = yearToEpochMs(indexValues[i]);
                }
            }
            return {
                result: {
                    kind: 'year',
                    mode: 'date',
                    indexValues,
                    min: yearToEpochMs(min),
                    max: yearToEpochMs(max),
                    count,
                    total,
                    allIntegers: true,
                    step: 1,
                    autoplayStep: 1,
                },
                count,
                total,
            };
        }
        const span = max - min;
        return {
            result: {
                kind: 'number',
                mode: 'numeric',
                indexValues,
                min,
                max,
                count,
                total,
                allIntegers,
                step: allIntegers ? 1 : span / 1000,
                autoplayStep: allIntegers ? 1 : span / 100,
            },
            count,
            total,
        };
    }

    // Categorical / string field: try to read every non-empty value as a
    // date. Values that fail to parse are simply left unmapped.
    for (let i = 0; i < values.length; i++) {
        const raw = values[i];
        if (isEmptyValue(raw)) continue;
        total++;
        const parsed =
            typeof raw === 'number' ? NaN : parseTimelineDate(String(raw));
        if (Number.isFinite(parsed)) {
            count++;
            indexValues[i] = parsed;
        }
    }
    if (total === 0) {
        return {
            result: null,
            reason: TIMELINE_REASON_NO_VALUES,
            count,
            total,
        };
    }
    if (count / total < DATE_PARSE_RATIO) {
        return {
            result: null,
            reason: TIMELINE_REASON_NOT_DATES,
            count,
            total,
        };
    }
    const mapped = indexValues.filter((v) => Number.isFinite(v));
    const min = getMin(mapped);
    const max = getMax(mapped);
    if (count < 2 || !(max > min)) {
        return {
            result: null,
            reason: TIMELINE_REASON_ONE_VALUE,
            count,
            total,
        };
    }
    return {
        result: {
            kind: 'date',
            mode: 'date',
            indexValues,
            min,
            max,
            count,
            total,
            allIntegers: mapped.every((v) => Number.isInteger(v)),
            step: 1,
            autoplayStep: 1,
        },
        count,
        total,
    };
}

export function classifyTimelineValues(
    values: Array<string | number>,
    isNumeric: boolean
): ClassifiedTimelineValues | null {
    return classifyTimelineValuesWithReason(values, isNumeric).result;
}

// Builds the object_id → slider value map for one metadata field, or null
// when the field is not eligible for the timeline.
export function resolveTimelineField(
    field: MetadataFieldLike
): ResolvedTimelineField | null {
    const entries = field.values ?? [];
    if (entries.length === 0) return null;
    const classified = classifyTimelineValues(
        entries.map((entry) => entry.value),
        !!field.is_numeric
    );
    if (!classified) return null;
    const { indexValues, ...rest } = classified;
    const valueMap = new Map<number, number>();
    for (let i = 0; i < entries.length; i++) {
        const value = indexValues[i];
        if (Number.isFinite(value)) {
            valueMap.set(Number(entries[i].object_id), value);
        }
    }
    return { name: field.name, valueMap, ...rest };
}

export function resolveTimelineFieldByName(
    metadata: MetadataFieldLike[] | undefined,
    name: string | null
): ResolvedTimelineField | null {
    if (!name || !metadata) return null;
    const field = metadata.find((f) => f && f.name === name);
    if (!field) return null;
    return resolveTimelineField(field);
}

// True while the named field is known from the summary but its values
// have not been loaded yet — the slider keeps the built-in date and the
// UI shows the field as loading rather than "unavailable".
export function isTimelineFieldPending(
    metadata: MetadataFieldLike[] | undefined,
    name: string | null
): boolean {
    if (!name || !metadata) return false;
    return isFieldPending(metadata.find((f) => f && f.name === name));
}

// Classify a field from its summary (no values loaded). Numeric fields are
// exact — count/min/max/all_integers come from the server — and a string
// field is judged from its value sample, so its option is marked `approx`.
export function classifySummaryField(field: MetadataFieldLike): TimelineFieldOption {
    const base = { name: field.name, label: field.name, builtin: false as const };
    const count = fieldValueCount(field);
    if (field.is_numeric) {
        const min = field.min;
        const max = field.max;
        if (count === 0 || min === undefined || max === undefined) {
            return { ...base, eligible: false, reason: TIMELINE_REASON_NO_VALUES, count: 0, total: 0 };
        }
        if (count < 2 || !(max > min)) {
            return { ...base, eligible: false, reason: TIMELINE_REASON_ONE_VALUE, count, total: count };
        }
        const isYear =
            !!field.all_integers && min >= YEAR_MIN && max < YEAR_MAX;
        return isYear
            ? { ...base, eligible: true, kind: 'year', mode: 'date', min: yearToEpochMs(min), max: yearToEpochMs(max), count, total: count }
            : { ...base, eligible: true, kind: 'number', mode: 'numeric', min, max, count, total: count };
    }
    const sample = field.sample ?? [];
    if (count === 0 || sample.length === 0) {
        return { ...base, eligible: false, reason: TIMELINE_REASON_NO_VALUES, count: 0, total: 0 };
    }
    const classified = classifyTimelineValuesWithReason(sample, false);
    // Scale the sample's mapped share to the field's real size.
    const ratio = classified.total > 0 ? classified.count / classified.total : 0;
    const estimated = Math.round(count * ratio);
    if (classified.result) {
        const r = classified.result;
        return {
            ...base,
            eligible: true,
            kind: r.kind,
            mode: r.mode,
            min: r.min,
            max: r.max,
            count: estimated,
            total: count,
            approx: true,
        };
    }
    return { ...base, eligible: false, reason: classified.reason, count: estimated, total: count, approx: true };
}

// Options for the "map timeline to…" picker: the built-in Date column
// first, then every metadata field that carries values, sorted by name.
// Ineligible entries explain why so the picker can show them disabled.
export function buildTimelineFieldOptions(
    metadata: MetadataFieldLike[] | undefined,
    dataPoints: Data[]
): TimelineFieldOption[] {
    const builtinRange = getMinMaxYears(dataPoints);
    let datedCount = 0;
    for (const item of dataPoints) {
        if (!Number.isNaN(getYearFromString(item.date ?? ''))) datedCount++;
    }
    const builtin: TimelineFieldOption = {
        name: null,
        label: BUILTIN_TIMELINE_LABEL,
        builtin: true,
        eligible: !!builtinRange,
        count: datedCount,
        total: dataPoints.length,
    };
    if (builtinRange) {
        builtin.kind = 'date';
        builtin.mode = 'date';
        builtin.min = builtinRange.min;
        builtin.max = builtinRange.max;
    } else {
        builtin.reason = TIMELINE_REASON_NO_DATES;
    }

    const fields = (metadata ?? [])
        .filter((f) => f && f.name && fieldValueCount(f) > 0)
        .slice()
        .sort((a, b) => a.name.localeCompare(b.name));

    const options: TimelineFieldOption[] = [builtin];
    for (const field of fields) {
        if (!hasFieldValues(field)) {
            options.push(classifySummaryField(field));
            continue;
        }
        const classified = classifyTimelineValuesWithReason(
            (field.values ?? []).map((entry) => entry.value),
            !!field.is_numeric
        );
        if (classified.result) {
            const r = classified.result;
            options.push({
                name: field.name,
                label: field.name,
                builtin: false,
                eligible: true,
                kind: r.kind,
                mode: r.mode,
                min: r.min,
                max: r.max,
                count: r.count,
                total: r.total,
            });
        } else {
            options.push({
                name: field.name,
                label: field.name,
                builtin: false,
                eligible: false,
                reason: classified.reason,
                count: classified.count,
                total: classified.total,
            });
        }
    }
    return options;
}

const numberFormatter = new Intl.NumberFormat('en-US', {
    maximumFractionDigits: 2,
});

// Human label for one slider value in the given mode.
export function formatTimelineValue(
    value: number,
    mode: TimelineMode,
    kind?: TimelineFieldKind
): string {
    if (!Number.isFinite(value)) return '';
    if (mode === 'id') {
        return `#${Math.round(value)}`;
    }
    if (mode === 'numeric') {
        return numberFormatter.format(value);
    }
    const date = new Date(value);
    if (kind === 'year') {
        return String(date.getUTCFullYear());
    }
    return date.toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        timeZone: 'UTC',
    });
}

// Range spanned by the loaded points' mapped values, or undefined unless at
// least two points map and max > min (the same eligibility rule as the
// field itself). Used by the store to size the slider for a custom field.
export const getMappedRange = (
    data: Data[],
    valueMap: Map<number, number> | null | undefined
): Range | undefined => {
    if (!valueMap) return undefined;
    const values: number[] = [];
    for (const item of data) {
        const value = valueMap.get(item.object_id);
        if (value !== undefined && Number.isFinite(value)) values.push(value);
    }
    if (values.length < 2) return undefined;
    const min = getMin(values);
    const max = getMax(values);
    if (!(max > min)) return undefined;
    return { min, max };
};

// Returns the numeric value an item contributes to the timeline. With a
// custom field's valueMap the mapped value wins (unmapped items fall back
// to maxDate). Otherwise, in id mode this is the source object_id (initial
// CSV row order); in date mode it's the parsed timestamp, falling back to
// maxDate when an item has no date.
export const getTimelineValue = (
    item: Data,
    mode: TimelineMode,
    maxDate: number,
    valueMap?: Map<number, number> | null
): number => {
    if (valueMap) {
        return valueMap.get(item.object_id) ?? maxDate;
    }
    if (mode === 'id') {
        return Number(item.object_id);
    }
    return item.date ? Date.parse(item.date) : maxDate;
};

// Window (in the SAME units the slider / minMaxYears use) spanning a set of
// object ids. Used to position the agent's "filter to these items" directive
// on the CLIENT's own timeline: the agent ranks by the server's Object.date,
// which need not share scale/origin with the per-point date the client plots,
// so trusting its absolute epoch-ms can land the window at the wrong end.
// Deriving the window from the cited points' own client values guarantees the
// window actually contains them. Returns undefined if none of the ids are in
// the loaded data (e.g. a live-folder item not yet in the map snapshot).
export const getTimelineWindowForIds = (
    ids: number[] | undefined,
    data: Data[],
    mode: TimelineMode,
    valueMap?: Map<number, number> | null
): Range | undefined => {
    if (!ids || ids.length === 0) return undefined;
    const idSet = new Set(ids);
    const maxDate = valueMap
        ? (getMappedRange(data, valueMap)?.max ?? 0)
        : (getMinMaxYears(data)?.max ?? 0);
    const values: number[] = [];
    for (const item of data) {
        // Highlight matching keys on item.id; accept object_id too for safety.
        if (!idSet.has(item.id) && !idSet.has(item.object_id)) continue;
        const value = getTimelineValue(item, mode, maxDate, valueMap);
        if (Number.isFinite(value)) values.push(value);
    }
    if (values.length === 0) return undefined;
    return { min: getMin(values), max: getMax(values) };
};

// ---------------------------------------------------------------------------
// Fixed-width windows. Instead of dragging two thumbs, the viewer can step
// through the map one calendar week or month at a time. Windows are
// calendar-aligned (weeks start on Monday) in local time for the built-in
// Object.date path and in UTC for a custom field, matching the labels the
// slider already shows for each path.
// ---------------------------------------------------------------------------

// 'year' is offered by the Algorithmic Mirror timeline only (ADR-074);
// the platform bar lists free / week / month.
export type TimelineWindow = 'free' | 'week' | 'month' | 'year';

// Start of the window containing `ms`.
export const getWindowStart = (
    ms: number,
    size: Exclude<TimelineWindow, 'free'>,
    utc = false
): number => {
    const d = new Date(ms);
    const year = utc ? d.getUTCFullYear() : d.getFullYear();
    const month = utc ? d.getUTCMonth() : d.getMonth();
    const make = (y: number, m: number, day: number) =>
        utc ? Date.UTC(y, m, day) : new Date(y, m, day).getTime();
    if (size === 'month') return make(year, month, 1);
    if (size === 'year') return make(year, 0, 1);
    const date = utc ? d.getUTCDate() : d.getDate();
    const weekday = utc ? d.getUTCDay() : d.getDay();
    // getDay(): 0 = Sunday. Shift so Monday is day 0 of the week.
    return make(year, month, date - ((weekday + 6) % 7));
};

// Start of the window `n` windows after the one starting at `start`.
// Built from calendar fields (not fixed ms) so DST shifts and uneven month
// lengths never drift the alignment.
export const addWindows = (
    start: number,
    size: Exclude<TimelineWindow, 'free'>,
    n: number,
    utc = false
): number => {
    const d = new Date(start);
    const year = utc ? d.getUTCFullYear() : d.getFullYear();
    const month = utc ? d.getUTCMonth() : d.getMonth();
    const date = utc ? d.getUTCDate() : d.getDate();
    const make = (y: number, m: number, day: number) =>
        utc ? Date.UTC(y, m, day) : new Date(y, m, day).getTime();
    if (size === 'year') return make(year + n, 0, 1);
    return size === 'month'
        ? make(year, month + n, 1)
        : make(year, month, date + 7 * n);
};

// The slider range covering one window. The timeline filter is inclusive
// at both ends, so the window ends 1 ms before the next one begins.
export const getWindowRange = (
    start: number,
    size: Exclude<TimelineWindow, 'free'>,
    utc = false
): Range => ({ min: start, max: addWindows(start, size, 1, utc) - 1 });

// Every window start overlapping `range`, in order. Capped so a malformed
// date (e.g. year 1 next to year 2025) can't allocate an enormous array.
export const MAX_TIMELINE_WINDOWS = 5000;
export const getWindowStarts = (
    range: Range,
    size: Exclude<TimelineWindow, 'free'>,
    utc = false
): number[] => {
    const starts: number[] = [];
    let start = getWindowStart(range.min, size, utc);
    while (start <= range.max && starts.length < MAX_TIMELINE_WINDOWS) {
        starts.push(start);
        start = addWindows(start, size, 1, utc);
    }
    return starts;
};

// Items per window, aligned with `starts` (ascending window starts from
// getWindowStarts). Items without a timeline value (undated, or unmapped
// under a custom field) are left out: on the slider they park at the max,
// but counting them would pile them all into the last window.
export const countPerWindow = (
    data: readonly Data[],
    starts: readonly number[],
    valueMap?: Map<number, number> | null
): number[] => {
    const counts = new Array<number>(starts.length).fill(0);
    if (starts.length === 0) return counts;
    for (const item of data) {
        // Overview placeholders are stand-ins for rows still streaming in.
        if (item.placeholder) continue;
        const value = valueMap
            ? valueMap.get(item.object_id)
            : item.date
              ? Date.parse(item.date)
              : undefined;
        if (value === undefined || !Number.isFinite(value)) continue;
        if (value < starts[0]) continue;
        // Last start ≤ value. Values past the final window's end only come
        // from a capped (MAX_TIMELINE_WINDOWS) list; they land in the last.
        let lo = 0;
        let hi = starts.length - 1;
        while (lo < hi) {
            const mid = (lo + hi + 1) >> 1;
            if (starts[mid] <= value) lo = mid;
            else hi = mid - 1;
        }
        counts[lo]++;
    }
    return counts;
};

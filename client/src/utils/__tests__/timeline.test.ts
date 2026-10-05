import { describe, it, expect } from 'vitest';

import Data from '@/types/Data';
import {
    BUILTIN_TIMELINE_LABEL,
    TIMELINE_REASON_NO_DATES,
    TIMELINE_REASON_NOT_DATES,
    TIMELINE_REASON_ONE_VALUE,
    buildTimelineFieldOptions,
    classifyTimelineValues,
    formatTimelineValue,
    getMappedRange,
    getTimelineValue,
    getTimelineWindowForIds,
    parseTimelineDate,
    resolveTimelineField,
    resolveTimelineFieldByName,
} from '../timeline';
import fixtureCases from './fixtures/timeline_field_cases.json';

interface FixtureCase {
    name: string;
    is_numeric: boolean;
    values: Array<string | number>;
    expect: null | {
        kind: 'date' | 'year' | 'number';
        mode: 'date' | 'numeric';
        count: number;
        min_year?: number;
        max_year?: number;
        min?: number;
        max?: number;
        all_integers: boolean;
    };
}

const cases = fixtureCases as FixtureCase[];

const makePoint = (id: number, date: string | null = null): Data =>
    ({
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
    }) as unknown as Data;

const utcYear = (ms: number) => new Date(ms).getUTCFullYear();

describe('classifyTimelineValues (shared fixture)', () => {
    it('loads a non-empty fixture', () => {
        expect(cases.length).toBeGreaterThan(0);
    });

    for (const c of cases) {
        it(`classifies "${c.name}" like the server`, () => {
            const result = classifyTimelineValues(c.values, c.is_numeric);
            if (c.expect === null) {
                expect(result).toBeNull();
                return;
            }
            expect(result).not.toBeNull();
            const r = result!;
            expect(r.kind).toBe(c.expect.kind);
            expect(r.mode).toBe(c.expect.mode);
            expect(r.count).toBe(c.expect.count);
            expect(r.allIntegers).toBe(c.expect.all_integers);
            // indexValues is parallel to the input and only maps `count`
            // of them.
            expect(r.indexValues).toHaveLength(c.values.length);
            expect(
                r.indexValues.filter((v) => Number.isFinite(v))
            ).toHaveLength(c.expect.count);
            expect(r.max).toBeGreaterThan(r.min);
            if (c.expect.mode === 'date') {
                expect(utcYear(r.min)).toBe(c.expect.min_year);
                expect(utcYear(r.max)).toBe(c.expect.max_year);
            } else {
                expect(r.min).toBe(c.expect.min);
                expect(r.max).toBe(c.expect.max);
            }
        });
    }

    it('gives integer numeric fields a unit step and fractional ones a 1/1000 step', () => {
        const ints = classifyTimelineValues([1, 2, 3, 10], true)!;
        expect(ints.step).toBe(1);
        expect(ints.autoplayStep).toBe(1);

        const floats = classifyTimelineValues([0, 0.5, 10], true)!;
        expect(floats.step).toBeCloseTo(10 / 1000);
        expect(floats.autoplayStep).toBeCloseTo(10 / 100);
    });

    it('maps integer years to Jan 1 UTC of that year', () => {
        const r = classifyTimelineValues([2001, 2003], true)!;
        expect(r.min).toBe(Date.UTC(2001, 0, 1));
        expect(r.max).toBe(Date.UTC(2003, 0, 1));
        expect(r.indexValues).toEqual([
            Date.UTC(2001, 0, 1),
            Date.UTC(2003, 0, 1),
        ]);
    });

    it('excludes empties from total so 80% is computed over non-empty values', () => {
        const r = classifyTimelineValues(
            ['2018-01-01', '', '2019-01-01', null as unknown as string],
            false
        )!;
        expect(r.total).toBe(2);
        expect(r.count).toBe(2);
    });
});

describe('parseTimelineDate', () => {
    it('pins naive ISO date-times to UTC like the server does', () => {
        expect(parseTimelineDate('2021-03-03T12:00:00')).toBe(
            Date.UTC(2021, 2, 3, 12, 0, 0)
        );
        expect(parseTimelineDate('2021-03-03 12:00:00')).toBe(
            Date.UTC(2021, 2, 3, 12, 0, 0)
        );
    });

    it('leaves offset-carrying and date-only strings to Date.parse', () => {
        expect(parseTimelineDate('2021-03-03')).toBe(Date.parse('2021-03-03'));
        expect(parseTimelineDate('2021-03-03T12:00:00+02:00')).toBe(
            Date.parse('2021-03-03T12:00:00+02:00')
        );
        expect(Number.isNaN(parseTimelineDate('apple'))).toBe(true);
    });
});

describe('resolveTimelineField', () => {
    it('builds an object_id → value map and skips unparseable values', () => {
        const field = {
            name: 'published',
            is_categorical: true,
            values: [
                { object_id: 1, value: '2020-01-01' },
                { object_id: 2, value: 'apple' },
                { object_id: 3, value: '2021-01-01' },
                { object_id: 4, value: '2022-01-01' },
                { object_id: 5, value: '2023-01-01' },
            ],
        };
        const resolved = resolveTimelineField(field)!;
        expect(resolved).not.toBeNull();
        expect(resolved.name).toBe('published');
        expect(resolved.kind).toBe('date');
        expect(resolved.mode).toBe('date');
        expect(resolved.valueMap.size).toBe(4);
        expect(resolved.valueMap.has(2)).toBe(false);
        expect(resolved.valueMap.get(1)).toBe(Date.parse('2020-01-01'));
        expect(resolved.valueMap.get(5)).toBe(Date.parse('2023-01-01'));
        expect(resolved.count).toBe(4);
        expect(resolved.total).toBe(5);
        expect(resolved.min).toBe(Date.parse('2020-01-01'));
        expect(resolved.max).toBe(Date.parse('2023-01-01'));
    });

    it('maps numeric fields to their raw numbers', () => {
        const resolved = resolveTimelineField({
            name: 'score',
            is_numeric: true,
            values: [
                { object_id: 10, value: 1.5 },
                { object_id: 11, value: 4 },
            ],
        })!;
        expect(resolved.mode).toBe('numeric');
        expect(resolved.kind).toBe('number');
        expect(resolved.valueMap.get(10)).toBe(1.5);
        expect(resolved.valueMap.get(11)).toBe(4);
        expect(resolved.allIntegers).toBe(false);
    });

    it('returns null for ineligible or empty fields', () => {
        expect(
            resolveTimelineField({
                name: 'category',
                values: [
                    { object_id: 1, value: 'apple' },
                    { object_id: 2, value: 'banana' },
                ],
            })
        ).toBeNull();
        expect(resolveTimelineField({ name: 'empty', values: [] })).toBeNull();
        expect(resolveTimelineField({ name: 'none' })).toBeNull();
    });
});

describe('resolveTimelineFieldByName', () => {
    const metadata = [
        {
            name: 'year',
            is_numeric: true,
            values: [
                { object_id: 1, value: 2001 },
                { object_id: 2, value: 2005 },
            ],
        },
    ];

    it('finds the field by name', () => {
        const resolved = resolveTimelineFieldByName(metadata, 'year')!;
        expect(resolved.kind).toBe('year');
        expect(resolved.valueMap.get(2)).toBe(Date.UTC(2005, 0, 1));
    });

    it('returns null for the built-in selection or a missing field', () => {
        expect(resolveTimelineFieldByName(metadata, null)).toBeNull();
        expect(resolveTimelineFieldByName(metadata, 'missing')).toBeNull();
        expect(resolveTimelineFieldByName(undefined, 'year')).toBeNull();
    });
});

describe('buildTimelineFieldOptions', () => {
    const metadata = [
        {
            name: 'zeta_score',
            is_numeric: true,
            values: [
                { object_id: 1, value: 1 },
                { object_id: 2, value: 2 },
            ],
        },
        {
            name: 'category',
            is_categorical: true,
            values: [
                { object_id: 1, value: 'apple' },
                { object_id: 2, value: 'banana' },
            ],
        },
        {
            name: 'constant',
            is_numeric: true,
            values: [
                { object_id: 1, value: 3 },
                { object_id: 2, value: 3 },
            ],
        },
        { name: 'empty', is_numeric: true, values: [] },
    ];

    it('puts the built-in Date option first, eligible when points carry dates', () => {
        const points = [
            makePoint(1, '2020-01-01'),
            makePoint(2, '2021-01-01'),
            makePoint(3),
        ];
        const options = buildTimelineFieldOptions(metadata, points);
        const builtin = options[0];
        expect(builtin.name).toBeNull();
        expect(builtin.builtin).toBe(true);
        expect(builtin.label).toBe(BUILTIN_TIMELINE_LABEL);
        expect(builtin.eligible).toBe(true);
        expect(builtin.kind).toBe('date');
        expect(builtin.mode).toBe('date');
        expect(builtin.count).toBe(2);
        expect(builtin.total).toBe(3);
        expect(builtin.min).toBe(Date.parse('2020-01-01'));
        expect(builtin.max).toBe(Date.parse('2021-01-01'));
    });

    it('marks the built-in option ineligible when no point has a date', () => {
        const options = buildTimelineFieldOptions(metadata, [
            makePoint(1),
            makePoint(2),
        ]);
        expect(options[0].eligible).toBe(false);
        expect(options[0].reason).toBe(TIMELINE_REASON_NO_DATES);
        expect(options[0].count).toBe(0);
        expect(options[0].total).toBe(2);
    });

    it('lists metadata fields sorted by name with reasons for ineligible ones', () => {
        const options = buildTimelineFieldOptions(metadata, []);
        const names = options.slice(1).map((o) => o.name);
        // 'empty' has no values and is skipped entirely.
        expect(names).toEqual(['category', 'constant', 'zeta_score']);

        const byName = Object.fromEntries(
            options.slice(1).map((o) => [o.name, o])
        );
        expect(byName.category.eligible).toBe(false);
        expect(byName.category.reason).toBe(TIMELINE_REASON_NOT_DATES);
        expect(byName.category.total).toBe(2);
        expect(byName.constant.eligible).toBe(false);
        expect(byName.constant.reason).toBe(TIMELINE_REASON_ONE_VALUE);
        expect(byName.zeta_score.eligible).toBe(true);
        expect(byName.zeta_score.kind).toBe('number');
        expect(byName.zeta_score.mode).toBe('numeric');
        expect(byName.zeta_score.min).toBe(1);
        expect(byName.zeta_score.max).toBe(2);
        expect(byName.zeta_score.count).toBe(2);
        expect(byName.zeta_score.builtin).toBe(false);
        expect(byName.zeta_score.label).toBe('zeta_score');
    });

    it('tolerates missing metadata', () => {
        const options = buildTimelineFieldOptions(undefined, []);
        expect(options).toHaveLength(1);
        expect(options[0].builtin).toBe(true);
    });
});

describe('formatTimelineValue', () => {
    it('formats ids as #N', () => {
        expect(formatTimelineValue(12, 'id')).toBe('#12');
        expect(formatTimelineValue(12.4, 'id')).toBe('#12');
    });

    it('formats numeric values with en-US grouping and ≤2 decimals', () => {
        expect(formatTimelineValue(1234.5678, 'numeric')).toBe('1,234.57');
        expect(formatTimelineValue(3, 'numeric')).toBe('3');
    });

    it('formats dates in UTC and years as the bare UTC year', () => {
        const ms = Date.UTC(2020, 0, 15);
        expect(formatTimelineValue(ms, 'date')).toBe('Jan 15, 2020');
        expect(formatTimelineValue(ms, 'date', 'date')).toBe('Jan 15, 2020');
        expect(formatTimelineValue(ms, 'date', 'year')).toBe('2020');
    });

    it('returns an empty string for non-finite input', () => {
        expect(formatTimelineValue(NaN, 'numeric')).toBe('');
        expect(formatTimelineValue(Infinity, 'date')).toBe('');
    });
});

describe('getTimelineValue / getMappedRange with a value map', () => {
    const valueMap = new Map<number, number>([
        [1, 10],
        [2, 20],
        [3, 30],
    ]);

    it('prefers the mapped value and falls back to maxDate for unmapped items', () => {
        expect(
            getTimelineValue(makePoint(2, '2020-01-01'), 'date', 999, valueMap)
        ).toBe(20);
        expect(
            getTimelineValue(
                makePoint(9, '2020-01-01'),
                'numeric',
                999,
                valueMap
            )
        ).toBe(999);
        // Without a map the legacy paths are untouched.
        expect(getTimelineValue(makePoint(2, '2020-01-01'), 'date', 999)).toBe(
            Date.parse('2020-01-01')
        );
        expect(getTimelineValue(makePoint(2), 'id', 999)).toBe(2);
        expect(getTimelineValue(makePoint(2), 'date', 999)).toBe(999);
    });

    it('spans only the loaded points and needs two distinct values', () => {
        expect(
            getMappedRange([makePoint(1), makePoint(3), makePoint(7)], valueMap)
        ).toEqual({
            min: 10,
            max: 30,
        });
        expect(
            getMappedRange([makePoint(1), makePoint(7)], valueMap)
        ).toBeUndefined();
        expect(getMappedRange([makePoint(1)], null)).toBeUndefined();
    });
});

describe('getTimelineWindowForIds', () => {
    const data = [
        makePoint(1, '2020-01-01'),
        makePoint(2, '2021-01-01'),
        makePoint(3, '2022-01-01'),
        makePoint(4),
    ];

    it('uses the value map when provided', () => {
        const valueMap = new Map<number, number>([
            [1, 5],
            [2, 50],
            [3, 500],
        ]);
        expect(
            getTimelineWindowForIds([1, 2], data, 'numeric', valueMap)
        ).toEqual({
            min: 5,
            max: 50,
        });
        // An unmapped cited item lands at the mapped max, like an undated
        // point does on the built-in axis.
        expect(
            getTimelineWindowForIds([1, 4], data, 'numeric', valueMap)
        ).toEqual({
            min: 5,
            max: 500,
        });
        expect(
            getTimelineWindowForIds([99], data, 'numeric', valueMap)
        ).toBeUndefined();
    });

    it('keeps the built-in date behaviour without a map', () => {
        expect(getTimelineWindowForIds([1, 3], data, 'date')).toEqual({
            min: Date.parse('2020-01-01'),
            max: Date.parse('2022-01-01'),
        });
        expect(getTimelineWindowForIds([], data, 'date')).toBeUndefined();
    });
});

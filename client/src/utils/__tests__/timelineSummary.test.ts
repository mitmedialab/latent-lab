import { describe, it, expect } from 'vitest';
import {
    buildTimelineFieldOptions,
    classifySummaryField,
    fieldValueCount,
    hasFieldValues,
    isFieldPending,
    isTimelineFieldPending,
    TIMELINE_REASON_NOT_DATES,
    TIMELINE_REASON_ONE_VALUE,
    TIMELINE_REASON_NO_VALUES,
    MetadataFieldLike,
} from '../timeline';

const yearField: MetadataFieldLike = {
    name: 'year', is_numeric: true, values: [], count: 1200, min: 1990, max: 2019, all_integers: true,
    sample: [1990, 2005],
};
const scoreField: MetadataFieldLike = {
    name: 'score', is_numeric: true, values: [], count: 1200, min: 0, max: 42.5, all_integers: false,
};
const dateField: MetadataFieldLike = {
    name: 'filed', is_categorical: true, values: [], count: 1000,
    sample: ['2020-01-01', '2021-06-15', 'not a date', '2019-03-03', '2020-07-07'],
};
const labelField: MetadataFieldLike = {
    name: 'label', is_categorical: true, values: [], count: 500, sample: ['apple', 'banana', 'cherry'],
};

describe('summary field helpers', () => {
    it('count/pending distinguish loaded, summary-only and empty fields', () => {
        expect(hasFieldValues(yearField)).toBe(false);
        expect(fieldValueCount(yearField)).toBe(1200);
        expect(isFieldPending(yearField)).toBe(true);
        const loaded = { ...yearField, values: [{ object_id: 1, value: 1999 }] };
        expect(hasFieldValues(loaded)).toBe(true);
        expect(fieldValueCount(loaded)).toBe(1);
        expect(isFieldPending(loaded)).toBe(false);
        const empty = { name: 'e', count: 0, values: [] };
        expect(fieldValueCount(empty)).toBe(0);
        expect(isFieldPending(empty)).toBe(false);
        expect(isTimelineFieldPending([yearField], 'year')).toBe(true);
        expect(isTimelineFieldPending([loaded], 'year')).toBe(false);
        expect(isTimelineFieldPending([yearField], 'nope')).toBe(false);
        expect(isTimelineFieldPending(undefined, 'year')).toBe(false);
    });
});

describe('classifySummaryField', () => {
    it('reads numeric fields exactly from the server stats', () => {
        const y = classifySummaryField(yearField);
        expect(y.eligible).toBe(true);
        expect(y.kind).toBe('year');
        expect(y.mode).toBe('date');
        expect(y.min).toBe(Date.UTC(1990, 0, 1));
        expect(y.max).toBe(Date.UTC(2019, 0, 1));
        expect(y.count).toBe(1200);
        expect(y.approx).toBeUndefined();
        const s = classifySummaryField(scoreField);
        expect(s.kind).toBe('number');
        expect(s.mode).toBe('numeric');
        expect(s.min).toBe(0);
        expect(s.max).toBe(42.5);
    });

    it('rejects numeric fields with one value or none', () => {
        expect(classifySummaryField({ ...scoreField, min: 3, max: 3 }).reason).toBe(TIMELINE_REASON_ONE_VALUE);
        expect(classifySummaryField({ ...scoreField, count: 1, min: 3, max: 3 }).reason).toBe(TIMELINE_REASON_ONE_VALUE);
        expect(classifySummaryField({ name: 'n', is_numeric: true, count: 0, values: [] }).reason).toBe(TIMELINE_REASON_NO_VALUES);
    });

    it('judges string fields from the sample and marks the result approximate', () => {
        const d = classifySummaryField(dateField);
        expect(d.eligible).toBe(true);
        expect(d.kind).toBe('date');
        expect(d.approx).toBe(true);
        expect(d.min).toBe(Date.parse('2019-03-03'));
        expect(d.max).toBe(Date.parse('2021-06-15'));
        // 4 of 5 sampled values parse (the 80% floor) → 800 of 1000 estimated.
        expect(d.count).toBe(800);
        expect(d.total).toBe(1000);
        const l = classifySummaryField(labelField);
        expect(l.eligible).toBe(false);
        expect(l.reason).toBe(TIMELINE_REASON_NOT_DATES);
        expect(l.approx).toBe(true);
    });
});

describe('buildTimelineFieldOptions with summary fields', () => {
    it('lists summary-only fields, uses loaded values when present, and skips empty ones', () => {
        const loadedFiled = {
            ...dateField,
            values: [
                { object_id: 1, value: '2020-01-01' },
                { object_id: 2, value: '2022-01-01' },
            ],
        };
        const options = buildTimelineFieldOptions(
            [yearField, loadedFiled, labelField, { name: 'empty', count: 0, values: [] }],
            []
        );
        const names = options.map((o) => o.name);
        expect(names).toEqual([null, 'filed', 'label', 'year']);
        const filed = options.find((o) => o.name === 'filed')!;
        expect(filed.approx).toBeUndefined(); // exact: values are loaded
        expect(filed.count).toBe(2);
        const year = options.find((o) => o.name === 'year')!;
        expect(year.kind).toBe('year');
        expect(year.count).toBe(1200);
        expect(options.find((o) => o.name === 'label')!.eligible).toBe(false);
    });
});

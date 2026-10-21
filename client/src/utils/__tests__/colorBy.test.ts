import { describe, it, expect } from 'vitest';

import {
    BUILT_IN_COLOR_BY_FIELD,
    buildDefaultColorByOptions,
    isBuiltInColorField,
    resolveDefaultColorBy,
} from '../colorBy';

const metadata = [
    { name: 'year', is_numeric: true },
    { name: 'region', is_numeric: false },
    { name: 'Cosine: climate', is_numeric: true, _conceptCosine: true },
];

describe('resolveDefaultColorBy (ADR-079)', () => {
    it('the built-in default is cluster on the platform build', () => {
        expect(BUILT_IN_COLOR_BY_FIELD).toBe('cluster');
        expect(isBuiltInColorField('cluster')).toBe(true);
        expect(isBuiltInColorField('group')).toBe(true);
        expect(isBuiltInColorField('year')).toBe(false);
    });

    it.each([undefined, null, '', '   '])(
        'unset (%j) → the built-in default',
        (v) => {
            expect(resolveDefaultColorBy(v, metadata, false)).toEqual({
                field: 'cluster',
                type: null,
            });
        }
    );

    it('cluster / group need no metadata', () => {
        expect(resolveDefaultColorBy('group', undefined, true)).toEqual({
            field: 'group',
            type: null,
        });
        expect(resolveDefaultColorBy(' cluster ', [], true)).toEqual({
            field: 'cluster',
            type: null,
        });
    });

    it('a metadata column takes its type from the field list', () => {
        expect(resolveDefaultColorBy('year', metadata, false)).toEqual({
            field: 'year',
            type: 'continuous',
        });
        expect(resolveDefaultColorBy('region', metadata, false)).toEqual({
            field: 'region',
            type: 'discrete',
        });
    });

    it('waits while the list is still loading, falls back once it is not', () => {
        expect(resolveDefaultColorBy('year', [], true)).toBeNull();
        expect(resolveDefaultColorBy('year', undefined, true)).toBeNull();
        expect(resolveDefaultColorBy('gone', metadata, false)).toEqual({
            field: 'cluster',
            type: null,
        });
    });

    it('never resolves to a session-only cosine field', () => {
        expect(
            resolveDefaultColorBy('Cosine: climate', metadata, false)
        ).toEqual({
            field: 'cluster',
            type: null,
        });
    });
});

describe('buildDefaultColorByOptions', () => {
    it('lists the two built-ins first, then the real columns, typed', () => {
        expect(buildDefaultColorByOptions(metadata)).toEqual([
            { value: 'cluster', label: 'Cluster', type: null },
            { value: 'group', label: 'Group', type: null },
            { value: 'year', label: 'year', type: 'continuous' },
            { value: 'region', label: 'region', type: 'discrete' },
        ]);
    });

    it('copes with no metadata and a column named like a built-in', () => {
        expect(buildDefaultColorByOptions(undefined)).toHaveLength(2);
        expect(
            buildDefaultColorByOptions([{ name: 'group' }, { name: '' }]).map(
                (o) => o.value
            )
        ).toEqual(['cluster', 'group']);
    });

    it('takes the brand label for the group row', () => {
        expect(buildDefaultColorByOptions([], 'Platform')[1].label).toBe(
            'Platform'
        );
    });
});

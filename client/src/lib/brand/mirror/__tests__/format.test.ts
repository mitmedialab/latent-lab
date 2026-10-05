import { describe, expect, it } from 'vitest';

import { dateRangeLabel, monthYear, stripBrandPrefix } from '../format';

describe('mirror format helpers', () => {
    it('monthYear is the lowercase month and the year', () => {
        // Mid-month so the local-time month is the same in every zone.
        expect(monthYear(Date.parse('2023-03-15T12:00:00Z'))).toBe('mar 2023');
    });

    it('dateRangeLabel spans the earliest to the latest parseable date', () => {
        const label = dateRangeLabel([
            { date: '2021-06-15T12:00:00Z' },
            { date: '' },
            { date: 'not a date' },
            { date: '2019-03-15T12:00:00Z' },
            { date: null },
            { date: '2026-09-15T12:00:00Z' },
        ]);
        expect(label).toBe('mar 2019 → sep 2026');
    });

    it('dateRangeLabel collapses a single month and is null with no dates', () => {
        expect(
            dateRangeLabel([
                { date: '2024-02-10T12:00:00Z' },
                { date: '2024-02-20T12:00:00Z' },
            ])
        ).toBe('feb 2024');
        expect(dateRangeLabel([{ date: '' }, { date: undefined }])).toBeNull();
        expect(dateRangeLabel([])).toBeNull();
    });

    it('stripBrandPrefix drops the deployment prefix the server adds', () => {
        expect(
            stripBrandPrefix('Algorithmic Mirror: 20250314-amber-lake-q7x2', 'Algorithmic Mirror')
        ).toBe('20250314-amber-lake-q7x2');
        // Case-insensitive on the brand, tolerant of surrounding whitespace.
        expect(stripBrandPrefix('  algorithmic mirror:  my map ', 'Algorithmic Mirror')).toBe('my map');
    });

    it('stripBrandPrefix leaves other names and a bare prefix alone', () => {
        expect(stripBrandPrefix('Quarterly Reading List', 'Algorithmic Mirror')).toBe(
            'Quarterly Reading List'
        );
        // A name that is nothing but the prefix is not emptied.
        expect(stripBrandPrefix('Algorithmic Mirror:', 'Algorithmic Mirror')).toBe(
            'Algorithmic Mirror:'
        );
        // The prefix must be a prefix.
        expect(stripBrandPrefix('My Algorithmic Mirror: x', 'Algorithmic Mirror')).toBe(
            'My Algorithmic Mirror: x'
        );
    });
});

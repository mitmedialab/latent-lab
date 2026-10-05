import { describe, it, expect } from 'vitest';
import { mergeOverview } from '../mergeOverview';
import Data from '@/types/Data';

const pt = (id: number): Data =>
    ({ id, object_id: id, x: id, y: id } as Data);

describe('mergeOverview', () => {
    it('fills the gap when fewer real points than overview', () => {
        const real = [pt(1), pt(2)];
        const overview = [pt(1), pt(2), pt(3), pt(4)];
        const merged = mergeOverview(real, overview);
        expect(merged.map((p) => p.id)).toEqual([1, 2, 3, 4]);
        // real points come first, unchanged
        expect(merged[0]).toBe(real[0]);
    });

    it('returns real points unchanged once they cover the overview', () => {
        const real = [pt(1), pt(2), pt(3), pt(4), pt(5)];
        const overview = [pt(1), pt(2), pt(3)];
        expect(mergeOverview(real, overview)).toBe(real);
    });

    it('handles empty overview', () => {
        const real = [pt(1)];
        expect(mergeOverview(real, [])).toBe(real);
    });
});

describe('mergeOverview when the stream and overview orders disagree', () => {
    // bounds.overview was built in one order and the pages arrive in
    // another (stream_key race, backfill finishing between the two calls,
    // a reprocess). Index-for-index replacement then keeps a placeholder
    // for a point that has ALSO arrived for real — two dots per id, one of
    // them uncoloured. Merge by id instead.
    it('never yields duplicate ids', () => {
        const overview = [pt(1), pt(2), pt(3), pt(4), pt(5)];
        const real = [pt(4), pt(5)]; // arrived first, in a different order
        const merged = mergeOverview(real, overview);
        const ids = merged.map((p) => p.id);
        expect(new Set(ids).size).toBe(ids.length);
        expect(ids.sort()).toEqual([1, 2, 3, 4, 5]);
        // real points first, unchanged, then only the not-yet-loaded placeholders
        expect(merged[0]).toBe(real[0]);
        expect(merged[1]).toBe(real[1]);
        expect(merged.slice(2).map((p) => p.id)).toEqual([1, 2, 3]);
    });

    it('still returns the real array itself once it covers the overview', () => {
        const overview = [pt(1), pt(2), pt(3)];
        const real = [pt(3), pt(2), pt(1)];
        expect(mergeOverview(real, overview)).toBe(real);
    });

    it('drops placeholders by id when more real points than overview but ids differ', () => {
        // A partially different overview (e.g. the dataset re-synced between
        // bounds and stream): real points win; stale placeholders vanish
        // only once real coverage is complete by COUNT, never duplicated.
        const overview = [pt(1), pt(2)];
        const real = [pt(1), pt(9)];
        expect(mergeOverview(real, overview)).toBe(real);
    });
});

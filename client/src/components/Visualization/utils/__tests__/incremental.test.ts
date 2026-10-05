import { describe, it, expect, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import {
    appendedRange,
    colorMapsEqual,
    isPrefixExtension,
    shallowEqualKeys,
    useIncrementalArrayMemo,
    useIncrementalFold,
} from '../incremental';

describe('isPrefixExtension / shallowEqualKeys', () => {
    it('detects append-only growth by identity', () => {
        const a = { id: 1 };
        const b = { id: 2 };
        expect(isPrefixExtension([a], [a, b])).toBe(true);
        expect(isPrefixExtension([a, b], [a, b])).toBe(true);
        expect(isPrefixExtension([], [a])).toBe(true);
        expect(isPrefixExtension([a, b], [a])).toBe(false);
        expect(isPrefixExtension([a], [{ id: 1 }, b])).toBe(false); // same shape, new object
        expect(isPrefixExtension([a, b], [b, a])).toBe(false);
    });

    it('compares keys element-wise with Object.is', () => {
        const m = new Map();
        expect(shallowEqualKeys([1, 'x', m], [1, 'x', m])).toBe(true);
        expect(shallowEqualKeys([1, 'x', m], [1, 'x', new Map()])).toBe(false);
        expect(shallowEqualKeys([1], [1, 2])).toBe(false);
        expect(shallowEqualKeys([NaN], [NaN])).toBe(true);
    });
});

describe('appendedRange (deck.gl _dataDiff)', () => {
    it('reports only the appended rows for a prefix extension', () => {
        const old = [{ id: 1 }, { id: 2 }];
        const next = [...old, { id: 3 }, { id: 4 }];
        expect(appendedRange(next, old)).toEqual([{ startRow: 2, endRow: 4 }]);
    });

    it('returns null (full update) for anything that is not an append', () => {
        const old = [{ id: 1 }, { id: 2 }];
        expect(appendedRange(old, old)).toBeNull();
        expect(appendedRange([old[1], old[0], { id: 3 }], old)).toBeNull();
        expect(appendedRange([{ id: 1 }, { id: 2 }, { id: 3 }], old)).toBeNull();
        expect(appendedRange([old[0]], old)).toBeNull();
        expect(appendedRange(undefined, old)).toBeNull();
        expect(appendedRange(old, undefined)).toBeNull();
    });
});

describe('colorMapsEqual', () => {
    it('compares keys and RGB bytes', () => {
        const a = new Map([['x', Uint8Array.from([1, 2, 3])]]);
        const b = new Map([['x', Uint8Array.from([1, 2, 3])]]);
        const c = new Map([['x', Uint8Array.from([1, 2, 4])]]);
        const d = new Map([['y', Uint8Array.from([1, 2, 3])]]);
        expect(colorMapsEqual(a, b)).toBe(true);
        expect(colorMapsEqual(a, c)).toBe(false);
        expect(colorMapsEqual(a, d)).toBe(false);
        expect(colorMapsEqual(a, new Map())).toBe(false);
    });
});

describe('useIncrementalArrayMemo', () => {
    it('builds once, then only formats appended rows, keeping earlier outputs by identity', () => {
        const build = vi.fn((items: readonly number[]) => items.map((n) => ({ n, sq: n * n })));
        let input = [1, 2, 3];
        const { result, rerender } = renderHook(() =>
            useIncrementalArrayMemo(input, ['k'], build)
        );
        const first = result.current;
        expect(first.map((o) => o.sq)).toEqual([1, 4, 9]);
        expect(build).toHaveBeenCalledTimes(1);

        input = [...input, 4, 5];
        rerender();
        const second = result.current;
        expect(second.map((o) => o.sq)).toEqual([1, 4, 9, 16, 25]);
        expect(build).toHaveBeenCalledTimes(2);
        expect(build.mock.calls[1][0]).toEqual([4, 5]);
        // Earlier output rows are the same objects → downstream _dataDiff
        // sees a prefix extension too.
        expect(second[0]).toBe(first[0]);
        expect(second[2]).toBe(first[2]);

        // Same input identity → cached, no work.
        rerender();
        expect(result.current).toBe(second);
        expect(build).toHaveBeenCalledTimes(2);
    });

    it('rebuilds from scratch when the key changes or the input is not an extension', () => {
        const build = vi.fn((items: readonly number[]) => items.map((n) => n * 2));
        let input = [1, 2];
        let key = ['a'];
        const { result, rerender } = renderHook(() =>
            useIncrementalArrayMemo(input, key, build)
        );
        expect(result.current).toEqual([2, 4]);
        key = ['b'];
        rerender();
        expect(build).toHaveBeenCalledTimes(2);
        expect(build.mock.calls[1][0]).toEqual([1, 2]);
        input = [2, 1, 3]; // reordered
        rerender();
        expect(build).toHaveBeenCalledTimes(3);
        expect(build.mock.calls[2][0]).toEqual([2, 1, 3]);
        expect(result.current).toEqual([4, 2, 6]);
    });

    it('honours canExtend=false by rebuilding', () => {
        const build = vi.fn((items: readonly number[]) => [...items]);
        let input = [1];
        const { rerender } = renderHook(() =>
            useIncrementalArrayMemo(input, [], build, false)
        );
        input = [1, 2];
        rerender();
        expect(build).toHaveBeenCalledTimes(2);
        expect(build.mock.calls[1][0]).toEqual([1, 2]);
    });
});

describe('useIncrementalFold', () => {
    it('resumes the fold from the previous length', () => {
        const fold = vi.fn((prev: Set<number> | null, data: readonly number[], from: number) => {
            const s = prev ?? new Set<number>();
            for (let i = from; i < data.length; i++) s.add(data[i] % 3);
            return s;
        });
        let input = [1, 2];
        const { result, rerender } = renderHook(() => useIncrementalFold(input, [], fold));
        expect(Array.from(result.current)).toEqual([1, 2]);
        input = [...input, 3, 4];
        rerender();
        expect(fold).toHaveBeenLastCalledWith(expect.any(Set), input, 2);
        expect(Array.from(result.current).sort()).toEqual([0, 1, 2]);
    });
});

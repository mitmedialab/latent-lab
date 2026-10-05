import { useRef } from 'react';

/**
 * Helpers for derivations that only ever see their input ARRAY GROW.
 *
 * During a progressive load every store commit appends to `dataPoints`, and
 * the derived arrays (cluster-field mapping, formatted/coloured points, the
 * deck.gl attribute buffers) used to be rebuilt from scratch for all n
 * points on every commit — O(n) work per commit, O(n²/chunk) over a load.
 * These helpers detect "the new input is the old input plus more rows" by a
 * cheap identity scan and let callers extend their previous output instead.
 */

/** True when `next` starts with exactly the elements of `prev` (by identity). */
export function isPrefixExtension<T>(prev: readonly T[], next: readonly T[]): boolean {
    if (next.length < prev.length) return false;
    for (let i = 0; i < prev.length; i++) {
        if (prev[i] !== next[i]) return false;
    }
    return true;
}

/** Element-wise identity comparison of two memo keys. */
export function shallowEqualKeys(a: readonly unknown[], b: readonly unknown[]): boolean {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
        if (!Object.is(a[i], b[i])) return false;
    }
    return true;
}

/**
 * deck.gl `_dataDiff`: when the new data array is the old one plus appended
 * rows, report only the appended range so the layer regenerates attributes
 * for those rows and writes them into the (over-allocated, copy-on-grow)
 * GPU buffers — instead of re-running every accessor for every point. Any
 * other change (reorder, removal, a swapped-in placeholder) returns null,
 * which deck.gl treats as a full update.
 */
export function appendedRange<T>(
    newData: readonly T[] | undefined,
    oldData: readonly T[] | undefined
): { startRow: number; endRow: number }[] | null {
    if (!Array.isArray(newData) || !Array.isArray(oldData)) return null;
    if (newData.length <= oldData.length) return null;
    if (!isPrefixExtension(oldData, newData)) return null;
    return [{ startRow: oldData.length, endRow: newData.length }];
}

/** Content equality for colour maps (Map<key, Uint8Array>). */
export function colorMapsEqual<K>(
    a: ReadonlyMap<K, Uint8Array>,
    b: ReadonlyMap<K, Uint8Array>
): boolean {
    if (a === b) return true;
    if (a.size !== b.size) return false;
    let equal = true;
    a.forEach((color, key) => {
        if (!equal) return;
        const other = b.get(key);
        if (!other || other.length !== color.length) {
            equal = false;
            return;
        }
        for (let i = 0; i < color.length; i++) {
            if (other[i] !== color[i]) {
                equal = false;
                return;
            }
        }
    });
    return equal;
}

interface FoldCache<T, S> {
    input: readonly T[];
    key: readonly unknown[];
    state: S;
}

/**
 * Like `useMemo(() => fold(input), [input, ...key])`, except that when the
 * input is a prefix extension of the previous input (and the key is the
 * same) `fold` is called with the previous state and the index to resume
 * from, so it only processes the appended rows.
 *
 * `fold(prev, input, from)`: `prev === null` means build from scratch
 * (`from` is 0); otherwise extend `prev` with `input[from..]` and return the
 * resulting state (it may mutate and return `prev`). The returned state is
 * what the hook yields. A StrictMode double render re-enters with the same
 * input identity and takes the cached result, so `fold` runs once per
 * distinct input.
 */
export function useIncrementalFold<T, S>(
    input: readonly T[],
    key: readonly unknown[],
    fold: (prev: S | null, input: readonly T[], from: number) => S,
    canExtend = true
): S {
    const ref = useRef<FoldCache<T, S> | null>(null);
    const cache = ref.current;
    if (cache && shallowEqualKeys(cache.key, key)) {
        if (cache.input === input) return cache.state;
        if (canExtend && isPrefixExtension(cache.input, input)) {
            const state =
                cache.input.length === input.length
                    ? cache.state
                    : fold(cache.state, input, cache.input.length);
            ref.current = { input, key, state };
            return state;
        }
    }
    const state = fold(null, input, 0);
    ref.current = { input, key, state };
    return state;
}

/**
 * `useIncrementalFold` for the common "map each row to an output row" case:
 * extends the previous output array with `build(appendedRows)`.
 */
export function useIncrementalArrayMemo<T, O>(
    input: readonly T[],
    key: readonly unknown[],
    build: (items: readonly T[]) => O[],
    canExtend = true
): O[] {
    return useIncrementalFold<T, O[]>(
        input,
        key,
        (prev, data, from) =>
            prev === null ? build(data) : prev.concat(build(data.slice(from))),
        canExtend
    );
}

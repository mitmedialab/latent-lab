import Data from '@/types/Data';
import Range from '@/types/Range';

export const getYearFromString = (dateStr: string) => {
    if (typeof dateStr == 'number') {
        return dateStr;
    }
    return Date.parse(dateStr);
};

/**
 * Single-pass min/max over a numeric array.
 *
 * Use these instead of `Math.min(...arr)` / `Math.max(...arr)`: spreading a
 * large array as call arguments overflows V8's argument-count limit and throws
 * `RangeError: Maximum call stack size exceeded` somewhere above ~10^5 elements.
 * That is exactly what crashed the visualization on large (~800k point)
 * datasets, so any min/max over a per-point array must go through these.
 */
export function arrayMin(arr: ArrayLike<number>): number {
    let min = Infinity;
    for (let i = 0; i < arr.length; i++) {
        if (arr[i] < min) min = arr[i];
    }
    return min;
}

export function arrayMax(arr: ArrayLike<number>): number {
    let max = -Infinity;
    for (let i = 0; i < arr.length; i++) {
        if (arr[i] > max) max = arr[i];
    }
    return max;
}

/** Single-pass `[min, max]` — one loop instead of two spreads. */
export function arrayExtent(arr: ArrayLike<number>): [number, number] {
    let min = Infinity;
    let max = -Infinity;
    for (let i = 0; i < arr.length; i++) {
        const v = arr[i];
        if (v < min) min = v;
        if (v > max) max = v;
    }
    return [min, max];
}

export const isProjectInRange = (
    data: Data,
    range: Range,
    showUnknown: boolean
) => {
    const year = getYearFromString(data.date ?? '');
    if (Number.isNaN(year)) {
        return showUnknown;
    } else {
        return year >= range.min && year <= range.max;
    }
};

export async function getJSONFromAPI<ResponseType>(
    url: string
): Promise<ResponseType> {
    const response = await fetch(url, { credentials: 'include' });
    if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}`);
    }
    const json = await response.json();
    return json;
}

export { getMinMaxYears } from './timeline';

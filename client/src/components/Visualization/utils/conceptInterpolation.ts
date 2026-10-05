import Data from '@/types/Data';
import ClusterLabel from '@/types/ClusterLabel';

/**
 * Bracketing helper: given a sorted list of variant k-values and a target k,
 * return (lowIdx, highIdx, t) such that variants[lowIdx].k ≤ k ≤ variants[highIdx].k
 * and t ∈ [0, 1] is the linear interpolation parameter.
 *
 * If k is below the min (resp. above the max), the bracket clamps to the
 * endpoints (lowIdx == highIdx, t = 0). Returns null if `variants` is empty.
 */
export interface BracketResult {
    lowIdx: number;
    highIdx: number;
    t: number;
    kLow: number;
    kHigh: number;
}

export function findInterpolationParams(
    sortedKs: number[],
    k: number
): BracketResult | null {
    if (sortedKs.length === 0) return null;
    if (sortedKs.length === 1) {
        return { lowIdx: 0, highIdx: 0, t: 0, kLow: sortedKs[0], kHigh: sortedKs[0] };
    }
    if (k <= sortedKs[0]) {
        return { lowIdx: 0, highIdx: 0, t: 0, kLow: sortedKs[0], kHigh: sortedKs[0] };
    }
    if (k >= sortedKs[sortedKs.length - 1]) {
        const last = sortedKs.length - 1;
        return { lowIdx: last, highIdx: last, t: 0, kLow: sortedKs[last], kHigh: sortedKs[last] };
    }
    for (let i = 0; i < sortedKs.length - 1; i++) {
        const a = sortedKs[i];
        const b = sortedKs[i + 1];
        if (k >= a && k <= b) {
            const span = b - a;
            const t = span === 0 ? 0 : (k - a) / span;
            return { lowIdx: i, highIdx: i + 1, t, kLow: a, kHigh: b };
        }
    }
    return null;
}

/**
 * Linearly interpolate per-object (x, y) coordinates between two variant
 * datasets using a bracket result. Both arrays must contain the same set of
 * objects (by id); items missing from either side fall back to whichever side
 * has them.
 */
export function interpolateCoordinates(
    low: Data[],
    high: Data[],
    t: number
): Data[] {
    if (low === high || t <= 0) return low;
    if (t >= 1) return high;

    const highById = new Map<number, Data>();
    for (const d of high) highById.set(d.object_id ?? d.id, d);

    const out: Data[] = new Array(low.length);
    for (let i = 0; i < low.length; i++) {
        const a = low[i];
        const b = highById.get(a.object_id ?? a.id);
        if (!b) {
            out[i] = a;
            continue;
        }
        out[i] = {
            ...a,
            x: a.x + (b.x - a.x) * t,
            y: a.y + (b.y - a.y) * t,
        };
    }
    return out;
}

/**
 * Crossfade two sets of cluster labels by emitting both with opacity weights.
 * Each label's `_alpha` field encodes its render opacity (1 - t for the
 * outgoing set, t for the incoming set). When t == 0 or t == 1, only the
 * dominant set is returned to avoid double-rendering.
 */
export interface FadingClusterLabel extends ClusterLabel {
    _alpha: number;
}

export function crossfadeClusterLabels(
    low: ClusterLabel[],
    high: ClusterLabel[],
    t: number
): FadingClusterLabel[] {
    if (t <= 0.001) return low.map((l) => ({ ...l, _alpha: 1 }));
    if (t >= 0.999) return high.map((l) => ({ ...l, _alpha: 1 }));
    return [
        ...low.map((l) => ({ ...l, _alpha: 1 - t })),
        ...high.map((l) => ({ ...l, _alpha: t })),
    ];
}

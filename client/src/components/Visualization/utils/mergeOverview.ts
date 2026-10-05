import Data from '@/types/Data';

/**
 * Merge streamed real points with the synthetic overview cloud.
 *
 * Real points come first, unchanged; then every overview point whose id has
 * NOT streamed in yet. Overview points are built in the same stream_order the
 * pages use, so in the common case this is the index-for-index replacement
 * it always was — but the merge is by id, so an order mismatch (stream_key
 * race, backfill finishing between the bounds call and the stream, a
 * reprocess) can never leave a placeholder beside its own real point.
 *
 * Returns the real array unchanged once it is at least as long as the
 * overview (identity return so React memo deps stay stable and no synthetic
 * points leak downstream). The id set is only built while placeholders are
 * still showing, i.e. for the first ~1000 points — never per chunk at scale.
 */
export function mergeOverview(dataPoints: Data[], overview: Data[]): Data[] {
    if (overview.length <= dataPoints.length) return dataPoints;
    const loaded = new Set<number>();
    for (let i = 0; i < dataPoints.length; i++) loaded.add(dataPoints[i].id);
    const merged = dataPoints.slice();
    for (let i = 0; i < overview.length; i++) {
        const p = overview[i];
        if (!loaded.has(p.id)) merged.push(p);
    }
    return merged;
}

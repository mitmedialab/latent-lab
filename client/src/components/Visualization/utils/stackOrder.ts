import FormattedData from '../types/FormattedData';
import { useIncrementalFold } from './incremental';

/**
 * One stacking order for the per-point detail layers.
 *
 * A thumbnail and its title are drawn by two deck.gl layers — every tile
 * first, then every title — so wherever tiles overlapped, EVERY title sat on
 * top of EVERY tile: the title of a tile underneath poked through the tile
 * covering it. Each point now has one depth, shared by its tile, its title
 * and its missing-tile placeholder, and the layers depth-test (deck.gl's
 * default, LEQUAL), so a point either sits entirely above a neighbour or
 * entirely below it, title included. Within a point, the title is drawn
 * after the tile at the same depth and wins the tie.
 *
 * The depth is the point's rank in the map's data order (`formattedData`,
 * the topic-first stream order — later points stack on top, as the draw
 * order already had it), spread over `STACK_Z_SPAN` of the view's depth
 * range, with clicked items lifted above every rank. The orthographic view
 * scales z by 2^zoom like x and y, and clips at ±1000, so a world z that
 * fits at the overview would be clipped a few zoom levels in;
 * `stackModelMatrix(zoom)` scales z back by 2^-zoom on these layers (a
 * uniform — no attribute regenerates on zoom), so the z an accessor returns
 * is the depth the GPU compares, at every zoom.
 */

/** View-space depth the ranks occupy: [0, STACK_Z_SPAN). */
export const STACK_Z_SPAN = 500;
/** Clicked items (the "pop on click" lift) start here, above every rank. */
export const STACK_Z_CLICKED = 600;
export const STACK_Z_CLICKED_STEP = 10;
/** Below the view's far plane (1000) with a margin. */
export const STACK_Z_MAX = 990;

/** Depth between consecutive ranks for a dataset of `total` points. */
export function stackZStep(total: number): number {
    return STACK_Z_SPAN / Math.max(1, total);
}

/**
 * The depth of a point: its rank × step, or the clicked lift when the point
 * is in the clicked list (`clickedIndex` ≥ 0; later clicks stack higher).
 * An unranked point (not in the map's data, e.g. a generated idea added
 * mid-fold) sits at 0, the bottom of the stack.
 */
export function stackZ(rank: number | undefined, zStep: number, clickedIndex = -1): number {
    if (clickedIndex >= 0) {
        return Math.min(STACK_Z_MAX, STACK_Z_CLICKED + clickedIndex * STACK_Z_CLICKED_STEP);
    }
    if (rank === undefined || !(rank >= 0)) return 0;
    return Math.min(STACK_Z_SPAN, rank * zStep);
}

/**
 * Column-major 4×4 that scales z by 2^-zoom, cancelling the orthographic
 * view's 2^zoom so a layer's z is its view-space depth.
 */
export function stackModelMatrix(zoom: number): number[] {
    const s = Number.isFinite(zoom) ? Math.pow(2, -zoom) : 1;
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, s, 0, 0, 0, 0, 1];
}

/** Extend (or build) the id → rank map for `points`, resuming at `from`. */
export function extendRanks(
    prev: Map<number, number> | null,
    points: readonly FormattedData[],
    from: number
): Map<number, number> {
    const ranks = prev ?? new Map<number, number>();
    for (let i = from; i < points.length; i++) ranks.set(points[i].id, i);
    return ranks;
}

/**
 * The id → rank map of the map's data, extended in place while the stream
 * appends (one Map for the whole load, not one per commit).
 */
export function useStackRanks(points: readonly FormattedData[]): ReadonlyMap<number, number> {
    return useIncrementalFold<FormattedData, Map<number, number>>(points, [], extendRanks);
}

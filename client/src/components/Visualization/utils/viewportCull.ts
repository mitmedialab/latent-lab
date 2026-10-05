import FormattedData from '../types/FormattedData';

/**
 * Viewport culling for the per-point text / icon layers.
 *
 * The title ("previews") TextLayer and the thumbnail IconLayers only ever
 * show once the camera is zoomed far enough in that a handful of points fill
 * the screen (previewCutOff / thumbnailCutOff grow with the dataset size).
 * Feeding them the whole dataset anyway meant deck.gl laid out and uploaded
 * ~45 glyphs × every point (5M+ glyph instances at 120k points) at load, on
 * every colour / highlight change, and — through a trigger that compares by
 * identity — on every zoom tick, for a layer that was invisible the whole
 * time. These helpers hand those layers exactly the points that can be on
 * screen (plus a margin so nothing pops while panning), or nothing while the
 * layer is hidden. What the user sees is unchanged: a title / thumbnail is
 * drawn for every point inside the viewport, at the same size and position.
 */

export interface WorldBounds {
    xMin: number;
    xMax: number;
    yMin: number;
    yMax: number;
}

/** Shared empty data array — a stable identity so deck.gl sees no change. */
export const EMPTY_POINTS: FormattedData[] = [];

/**
 * World-space rectangle visible through an OrthographicView, grown by
 * `margin` × the viewport size on every side (0.5 = a 2×2-viewport window).
 * deck.gl's OrthographicViewport maps `2^zoom` pixels per world unit around
 * `target`; the y flip does not matter for a symmetric rectangle.
 */
export function orthographicViewBounds(
    target: ArrayLike<number> | null | undefined,
    zoom: number,
    width: number,
    height: number,
    margin: number
): WorldBounds {
    const scale = Math.pow(2, zoom);
    const halfW = (width / scale) * (0.5 + margin);
    const halfH = (height / scale) * (0.5 + margin);
    const tx = target && Number.isFinite(target[0]) ? target[0] : 0;
    const ty = target && Number.isFinite(target[1]) ? target[1] : 0;
    return { xMin: tx - halfW, xMax: tx + halfW, yMin: ty - halfH, yMax: ty + halfH };
}

/**
 * The points rendered inside `bounds` (at their snapped position when
 * snap-to-grid supplies one), in their original order. When the selection is
 * identical to `prev` (same ids, same order) `prev` itself is returned so
 * downstream memos and deck.gl's data diff see no change while the camera
 * moves within the margin.
 */
export function selectPointsInBounds(
    points: readonly FormattedData[],
    snapPositions: ReadonlyMap<number, readonly [number, number]> | null | undefined,
    bounds: WorldBounds,
    prev?: readonly FormattedData[]
): FormattedData[] {
    const { xMin, xMax, yMin, yMax } = bounds;
    const out: FormattedData[] = [];
    for (let i = 0; i < points.length; i++) {
        const d = points[i];
        let x = d.x;
        let y = d.y;
        if (snapPositions) {
            const snapped = snapPositions.get(d.id);
            if (snapped) {
                x = snapped[0];
                y = snapped[1];
            }
        }
        if (x < xMin || x > xMax || y < yMin || y > yMax) continue;
        out.push(d);
    }
    if (prev && prev.length === out.length) {
        let same = true;
        for (let i = 0; i < out.length; i++) {
            if (prev[i] !== out[i]) {
                same = false;
                break;
            }
        }
        if (same) return prev as FormattedData[];
    }
    return out;
}

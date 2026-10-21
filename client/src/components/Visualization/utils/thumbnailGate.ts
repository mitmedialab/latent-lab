import FormattedData from '../types/FormattedData';
import type { WorldBounds } from './viewportCull';

/**
 * When progressive-disclosure thumbnails (Show Thumbnails OFF) become
 * visible.
 *
 * The map used to reveal them only past `thumbnailCutOff`, a zoom chosen
 * from the dataset's total size (5 / 6 / 10 / 18 for < 1k / < 10k / < 100k /
 * more points). Map coordinates are fitted to the window, so at those zooms
 * the viewport covers `window / 2^cutoff` world units of a map a few hundred
 * units wide: measured in the perf harness, a 20k-point dataset had ZERO
 * points on screen at its cutoff, and above ~10k points you had to land the
 * camera on a single point to ever see a tile. Those cutoffs were a
 * performance guard from before the per-point layers were viewport-culled.
 *
 * Now the cutoff still applies as before, but tiles ALSO show as soon as few
 * enough points are inside the viewport — whatever the dataset size — with
 * hysteresis so a pan along the boundary does not flicker. The count comes
 * from the same viewport cull the title layer already runs.
 */

/** On-screen points at or below which thumbnails show. ~40 non-overlapping
 *  150 px tiles fit a laptop viewport; dense clusters overlap, as they do
 *  past the cutoff today. */
export const THUMBNAIL_DENSITY_CAP = 40;
/** Once showing, thumbnails stay until MORE than this many points are on
 *  screen (hysteresis against flicker while panning). */
export const THUMBNAIL_DENSITY_RELEASE = 60;
/** The density gate never runs below this zoom (or below `previewCutOff`
 *  when that is lower): at the overview the viewport holds the whole map and
 *  the O(n) count would be wasted. */
export const THUMBNAIL_DENSITY_MIN_ZOOM = 6;

export const densityGateMinZoom = (previewCutOff: number): number =>
    Math.min(previewCutOff, THUMBNAIL_DENSITY_MIN_ZOOM);

/** How many of `points` fall inside `bounds` (at their snapped position when
 *  snap-to-grid supplies one). */
export function countInBounds(
    points: readonly FormattedData[],
    snapPositions: ReadonlyMap<number, readonly [number, number]> | null | undefined,
    bounds: WorldBounds
): number {
    const { xMin, xMax, yMin, yMax } = bounds;
    let n = 0;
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
        n++;
    }
    return n;
}

export interface ProgressiveThumbnailArgs {
    zoom: number;
    /** The dataset-size cutoff (previewCutOff + 2); past it tiles always show. */
    thumbnailCutOff: number;
    /** `densityGateMinZoom(previewCutOff)`: below it the density rule is off. */
    gateMinZoom: number;
    /** Points strictly inside the viewport (no pan margin). */
    onScreen: number;
    /** What the previous render decided — the hysteresis input. */
    wasShowing: boolean;
}

export function progressiveThumbnailsShowing(args: ProgressiveThumbnailArgs): boolean {
    const { zoom, thumbnailCutOff, gateMinZoom, onScreen, wasShowing } = args;
    if (zoom > thumbnailCutOff) return true;
    if (zoom < gateMinZoom) return false;
    return onScreen <= (wasShowing ? THUMBNAIL_DENSITY_RELEASE : THUMBNAIL_DENSITY_CAP);
}

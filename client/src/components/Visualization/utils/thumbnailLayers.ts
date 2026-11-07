import FormattedData from '../types/FormattedData';
import { EMPTY_POINTS } from './viewportCull';

/**
 * Which thumbnail (atlas) layers the map mounts, and with what data.
 *
 * deck.gl loads an IconLayer's `iconAtlas` when the layer is first created
 * and frees the texture when the layer leaves the layer list (the async
 * `image` prop is released on finalize). The map builds one RoundedIconLayer
 * per atlas texture, and used to build it ONLY while that atlas had points
 * to draw — so with progressive disclosure, where the culled per-atlas data
 * is empty whenever thumbnails are hidden, every zoom-out dropped every atlas
 * layer and every zoom-in created them again from scratch: a fresh download
 * of each multi-MB atlas PNG (served `no-cache`, so the browser cannot reuse
 * it), a decode and a GPU upload, during which the layer draws nothing. That
 * was the multi-second gap between the titles switching to the thumbnail
 * band and the tiles appearing, on every zoom-in, not just the first.
 *
 * The rule now: an atlas that holds a tile for at least one point of the
 * dataset is mounted for as long as the atlas exists — with the stable empty
 * array and `visible: false` while thumbnails are hidden — so its texture is
 * fetched once, when the map opens, and stays resident. Toggling `visible`
 * and swapping a few hundred culled points in and out is what a zoom costs.
 */
export interface AtlasLayerPlan {
    /** The points this atlas layer draws (the culled set, or the shared
     *  empty array while thumbnails are hidden). */
    data: FormattedData[];
    /** Whether deck.gl draws the layer. The layer is mounted either way. */
    visible: boolean;
}

export function planAtlasLayers(
    /** Every point whose tile lives in the atlas, per atlas (zoom-independent). */
    dataPerAtlas: readonly (readonly FormattedData[])[] | null | undefined,
    /** The points to draw per atlas right now (viewport-culled; empty while
     *  hidden), or null when nothing has been culled yet. */
    thumbnailPointsPerAtlas: readonly (readonly FormattedData[])[] | null | undefined,
    thumbnailsShowing: boolean
): Array<AtlasLayerPlan | null> {
    if (!dataPerAtlas) return [];
    return dataPerAtlas.map((all, i) => {
        // No point of the dataset has a tile in this atlas: nothing it could
        // ever draw, so it is not mounted (and its texture never loaded).
        if (all.length === 0) return null;
        const data = (thumbnailPointsPerAtlas?.[i] ?? EMPTY_POINTS) as FormattedData[];
        return { data, visible: thumbnailsShowing && data.length > 0 };
    });
}

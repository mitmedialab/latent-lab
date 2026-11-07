import { describe, it, expect } from 'vitest';
import { planAtlasLayers } from '../thumbnailLayers';
import { EMPTY_POINTS } from '../viewportCull';
import type FormattedData from '../../types/FormattedData';

const pt = (id: number) => ({ id, x: id, y: -id }) as unknown as FormattedData;

const atlas0 = [pt(1), pt(2), pt(3)];
const atlas1 = [pt(4), pt(5)];

describe('planAtlasLayers', () => {
    it('mounts every atlas that holds a tile, invisible with no data, while thumbnails are hidden', () => {
        // Hidden: the culled per-atlas data is the shared empty array.
        const plans = planAtlasLayers([atlas0, atlas1], [EMPTY_POINTS, EMPTY_POINTS], false);
        expect(plans).toHaveLength(2);
        for (const plan of plans) {
            expect(plan).not.toBeNull();
            expect(plan!.visible).toBe(false);
            expect(plan!.data).toBe(EMPTY_POINTS);
        }
    });

    it('keeps the same atlases mounted when thumbnails show, now visible with the culled points', () => {
        const hidden = planAtlasLayers([atlas0, atlas1], [EMPTY_POINTS, EMPTY_POINTS], false);
        const culled = [[pt(2)], [pt(4), pt(5)]];
        const shown = planAtlasLayers([atlas0, atlas1], culled, true);
        // The regression guard: the set of mounted layers must not change
        // with visibility, or deck.gl frees and reloads the atlas textures on
        // every zoom across the thumbnail threshold.
        expect(shown.map((p) => p !== null)).toEqual(hidden.map((p) => p !== null));
        expect(shown[0]).toEqual({ data: culled[0], visible: true });
        expect(shown[1]).toEqual({ data: culled[1], visible: true });
    });

    it('does not draw an atlas whose tiles are all off screen, but keeps it mounted', () => {
        const plans = planAtlasLayers([atlas0, atlas1], [[pt(1)], EMPTY_POINTS], true);
        expect(plans[0]).toEqual({ data: [pt(1)], visible: true });
        expect(plans[1]).toEqual({ data: EMPTY_POINTS, visible: false });
    });

    it('never mounts an atlas no point of the dataset uses', () => {
        const plans = planAtlasLayers([atlas0, []], [[pt(1)], EMPTY_POINTS], true);
        expect(plans[0]).not.toBeNull();
        expect(plans[1]).toBeNull();
    });

    it('Show Thumbnails hands every atlas its full slice', () => {
        const plans = planAtlasLayers([atlas0, atlas1], [atlas0, atlas1], true);
        expect(plans[0]).toEqual({ data: atlas0, visible: true });
        expect(plans[1]).toEqual({ data: atlas1, visible: true });
    });

    it('falls back to the empty array before anything has been culled, and to nothing without atlases', () => {
        const plans = planAtlasLayers([atlas0], null, true);
        expect(plans[0]).toEqual({ data: EMPTY_POINTS, visible: false });
        expect(planAtlasLayers(null, null, true)).toEqual([]);
    });
});

/**
 * The home tile's seeded glow: stable per dataset, violet on the platform,
 * the brand's moss / teal / ocean tones on filescape (ADR-074).
 */
import { describe, expect, it } from 'vitest';

import { tileGradient } from '@/components/HomeApp/tileGradient';

const hues = (css: string) =>
    Array.from(css.matchAll(/hsla\((-?\d+)/g)).map((m) => Number(m[1]));

const DATASETS = Array.from({ length: 40 }, (_, i) => ({
    id: i * 37 + 1,
    status: 'complete',
    created_at: new Date(Date.UTC(2025, i % 12, (i % 27) + 1)).toISOString(),
    num_objects: i * 513,
}));

describe('tileGradient', () => {
    it('draws nothing for a dataset that is not finished', () => {
        for (const status of ['pending', 'processing', 'error', 'deleting']) {
            expect(
                tileGradient({ ...DATASETS[3], status }, { light: true, filescape: true })
            ).toBeUndefined();
        }
    });

    it('is stable for the same dataset', () => {
        const opts = { light: true, filescape: true };
        expect(tileGradient(DATASETS[5], opts)).toBe(tileGradient({ ...DATASETS[5] }, opts));
    });

    it('platform: violet hues over the dark and the warm-paper bases, as before', () => {
        for (const d of DATASETS) {
            const dark = tileGradient(d, { light: false, filescape: false })!;
            const light = tileGradient(d, { light: true, filescape: false })!;
            for (const h of [...hues(dark), ...hues(light)]) {
                expect(h).toBeGreaterThanOrEqual(200);
                expect(h).toBeLessThanOrEqual(320);
            }
            expect(dark).toContain('#0b0916');
            expect(light).toContain('#f3effa');
        }
    });

    it('filescape: green-to-blue tones on the white canvas ground, never violet', () => {
        for (const d of DATASETS) {
            const css = tileGradient(d, { light: true, filescape: true })!;
            expect(hues(css)).toHaveLength(3);
            for (const h of hues(css)) {
                expect(h).toBeGreaterThanOrEqual(80);
                expect(h).toBeLessThanOrEqual(230);
            }
            expect(css).toContain('#fcfdfe');
            expect(css).not.toContain('#f3effa');
        }
    });
});

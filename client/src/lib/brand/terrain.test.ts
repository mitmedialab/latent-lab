import { describe, expect, it } from 'vitest';

import {
    DROPWELL_SEEDS,
    TERRAIN_LEVELS,
    buildTerrainPaths,
    scatterPoints,
    terrainStroke,
} from './terrain';

describe('buildTerrainPaths', () => {
    it('produces smoothed closed contours at ascending levels', () => {
        const contours = buildTerrainPaths(DROPWELL_SEEDS, 230, 110, { step: 5 });
        expect(contours.length).toBeGreaterThan(5);
        for (const c of contours) {
            expect(c.d.startsWith('M')).toBe(true);
            expect(c.d).toContain('C'); // Catmull-Rom → cubic Béziers
            expect(c.level).toBeGreaterThanOrEqual(0);
            expect(c.level).toBeLessThan(TERRAIN_LEVELS.length);
        }
        // levels are emitted outer → inner
        const levels = contours.map((c) => c.level);
        expect(levels).toEqual([...levels].sort((a, b) => a - b));
    });

    it('is deterministic and empty without seeds', () => {
        const a = buildTerrainPaths(DROPWELL_SEEDS, 230, 110, { step: 5 });
        const b = buildTerrainPaths(DROPWELL_SEEDS, 230, 110, { step: 5 });
        expect(a).toEqual(b);
        expect(buildTerrainPaths([], 100, 100)).toEqual([]);
    });
});

describe('terrainStroke', () => {
    it('follows the handoff ramp: opacity 0.14 + 0.02·level, width 0.8 → 0.95', () => {
        expect(terrainStroke(0)).toEqual({ opacity: 0.14, width: 0.8 });
        expect(terrainStroke(2).width).toBe(0.8);
        expect(terrainStroke(3).width).toBe(0.95);
        expect(terrainStroke(9).opacity).toBeCloseTo(0.32);
    });
});

describe('scatterPoints', () => {
    it('is seeded (stable across calls) and bounded to ~2.3σ', () => {
        const seeds = [{ x: 100, y: 100, sx: 20, sy: 10, w: 1, n: 200, tone: '#000' }];
        const a = scatterPoints(seeds);
        const b = scatterPoints(seeds);
        expect(a).toEqual(b);
        expect(a).toHaveLength(200);
        for (const p of a) {
            expect(Math.abs(p.x - 100)).toBeLessThanOrEqual(2.3 * 20 * 0.78 + 1e-9);
            expect(Math.abs(p.y - 100)).toBeLessThanOrEqual(2.3 * 10 * 0.78 + 1e-9);
        }
    });
});

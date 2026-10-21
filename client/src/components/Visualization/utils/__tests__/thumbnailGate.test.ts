import { describe, it, expect } from 'vitest';
import {
    THUMBNAIL_DENSITY_CAP,
    THUMBNAIL_DENSITY_MIN_ZOOM,
    THUMBNAIL_DENSITY_RELEASE,
    countInBounds,
    densityGateMinZoom,
    progressiveThumbnailsShowing,
} from '../thumbnailGate';
import { orthographicViewBounds } from '../viewportCull';
import type FormattedData from '../../types/FormattedData';

const pt = (id: number, x: number, y: number) => ({ id, x, y }) as unknown as FormattedData;

describe('densityGateMinZoom', () => {
    it('is the title band start, capped at the fixed floor', () => {
        expect(densityGateMinZoom(3)).toBe(3);
        expect(densityGateMinZoom(4)).toBe(4);
        expect(densityGateMinZoom(8)).toBe(THUMBNAIL_DENSITY_MIN_ZOOM);
        expect(densityGateMinZoom(16)).toBe(THUMBNAIL_DENSITY_MIN_ZOOM);
    });
});

describe('countInBounds', () => {
    const points = [pt(1, 0, 0), pt(2, 5, 5), pt(3, -5, 5), pt(4, 50, 50), pt(5, 10, -10)];

    it('counts the points inside a world rectangle, edges included', () => {
        expect(countInBounds(points, null, { xMin: -5, xMax: 5, yMin: -5, yMax: 5 })).toBe(3);
        expect(countInBounds(points, null, { xMin: 100, xMax: 200, yMin: 0, yMax: 1 })).toBe(0);
        expect(countInBounds([], null, { xMin: -1, xMax: 1, yMin: -1, yMax: 1 })).toBe(0);
    });

    it('uses snapped positions when snap-to-grid supplies them', () => {
        const snapped = new Map<number, readonly [number, number]>([[4, [1, 1]], [1, [99, 99]]]);
        expect(countInBounds(points, snapped, { xMin: -5, xMax: 5, yMin: -5, yMax: 5 })).toBe(3);
    });

    it('agrees with the viewport bounds the layers are culled with (margin 0)', () => {
        // 1000x500 px viewport at zoom 2 (4 px per unit) centred on 0,0 → ±125 × ±62.5 units.
        const bounds = orthographicViewBounds([0, 0], 2, 1000, 500, 0);
        expect(bounds).toEqual({ xMin: -125, xMax: 125, yMin: -62.5, yMax: 62.5 });
        expect(countInBounds([pt(1, 120, 60), pt(2, 130, 0), pt(3, 0, 70)], null, bounds)).toBe(1);
    });
});

describe('progressiveThumbnailsShowing', () => {
    const base = { thumbnailCutOff: 10, gateMinZoom: 6, wasShowing: false };

    it('keeps the dataset-size cutoff: past it tiles always show', () => {
        expect(progressiveThumbnailsShowing({ ...base, zoom: 10.01, onScreen: 5000 })).toBe(true);
        expect(progressiveThumbnailsShowing({ ...base, zoom: 10, onScreen: 5000 })).toBe(false);
    });

    it('never runs the density rule below the gate floor', () => {
        expect(progressiveThumbnailsShowing({ ...base, zoom: 5.99, onScreen: 0 })).toBe(false);
        expect(progressiveThumbnailsShowing({ ...base, zoom: 5.99, onScreen: 1 })).toBe(false);
    });

    it('shows tiles between the floor and the cutoff when few points are on screen', () => {
        expect(progressiveThumbnailsShowing({ ...base, zoom: 6, onScreen: THUMBNAIL_DENSITY_CAP })).toBe(true);
        expect(progressiveThumbnailsShowing({ ...base, zoom: 6, onScreen: THUMBNAIL_DENSITY_CAP + 1 })).toBe(false);
        expect(progressiveThumbnailsShowing({ ...base, zoom: 8, onScreen: 0 })).toBe(true);
        expect(progressiveThumbnailsShowing({ ...base, zoom: 8, onScreen: 1200 })).toBe(false);
    });

    it('holds with hysteresis once showing', () => {
        const showing = { ...base, wasShowing: true };
        expect(progressiveThumbnailsShowing({ ...showing, zoom: 7, onScreen: THUMBNAIL_DENSITY_RELEASE })).toBe(true);
        expect(progressiveThumbnailsShowing({ ...showing, zoom: 7, onScreen: THUMBNAIL_DENSITY_RELEASE + 1 })).toBe(false);
        // Hysteresis never overrides the floor.
        expect(progressiveThumbnailsShowing({ ...showing, zoom: 5, onScreen: 1 })).toBe(false);
        expect(THUMBNAIL_DENSITY_RELEASE).toBeGreaterThan(THUMBNAIL_DENSITY_CAP);
    });

    it('matches the measured cases: a 20k map at its cutoff, a 5k map at the title band', () => {
        // 20k points: previewCutOff 8, cutoff 10. At zoom 10.4 the harness saw
        // 0 points on screen — tiles show now (there is room), and at zoom 7
        // with a dense cluster (hundreds on screen) they do not.
        expect(progressiveThumbnailsShowing({ zoom: 10.4, thumbnailCutOff: 10, gateMinZoom: 6, onScreen: 0, wasShowing: false })).toBe(true);
        expect(progressiveThumbnailsShowing({ zoom: 7, thumbnailCutOff: 10, gateMinZoom: 6, onScreen: 300, wasShowing: false })).toBe(false);
        expect(progressiveThumbnailsShowing({ zoom: 8.5, thumbnailCutOff: 10, gateMinZoom: 6, onScreen: 12, wasShowing: false })).toBe(true);
        // 5k points: previewCutOff 4, cutoff 6; three points on screen at zoom 5.
        expect(progressiveThumbnailsShowing({ zoom: 5, thumbnailCutOff: 6, gateMinZoom: 4, onScreen: 3, wasShowing: false })).toBe(true);
        expect(progressiveThumbnailsShowing({ zoom: 3.5, thumbnailCutOff: 6, gateMinZoom: 4, onScreen: 3, wasShowing: false })).toBe(false);
    });
});

import { describe, it, expect } from 'vitest';
import {
    STACK_Z_CLICKED,
    STACK_Z_MAX,
    STACK_Z_SPAN,
    extendRanks,
    stackModelMatrix,
    stackZ,
    stackZStep,
} from '../stackOrder';
import type FormattedData from '../../types/FormattedData';

const pt = (id: number) => ({ id, x: id, y: -id }) as unknown as FormattedData;

describe('stackZ', () => {
    const step = stackZStep(1000);

    it('stacks later points above earlier ones, all inside the rank span', () => {
        expect(stackZ(0, step)).toBe(0);
        expect(stackZ(1, step)).toBeGreaterThan(stackZ(0, step));
        expect(stackZ(999, step)).toBeGreaterThan(stackZ(500, step));
        expect(stackZ(999, step)).toBeLessThan(STACK_Z_SPAN);
    });

    it('keeps the rank span for any dataset size (a rank past the total clamps)', () => {
        expect(stackZ(10, stackZStep(10))).toBe(STACK_Z_SPAN);
        expect(stackZ(10_000_000, stackZStep(100))).toBe(STACK_Z_SPAN);
        expect(stackZStep(0)).toBe(STACK_Z_SPAN);
    });

    it('lifts clicked items above every rank, later clicks higher, below the far plane', () => {
        const top = stackZ(999_999, stackZStep(1_000_000));
        expect(stackZ(0, step, 0)).toBe(STACK_Z_CLICKED);
        expect(stackZ(0, step, 0)).toBeGreaterThan(top);
        expect(stackZ(0, step, 3)).toBeGreaterThan(stackZ(0, step, 2));
        expect(stackZ(0, step, 10_000)).toBe(STACK_Z_MAX);
        expect(STACK_Z_MAX).toBeLessThan(1000);
    });

    it('puts an unranked point at the bottom', () => {
        expect(stackZ(undefined, step)).toBe(0);
        expect(stackZ(NaN, step)).toBe(0);
    });
});

describe('stackModelMatrix', () => {
    it('scales only z, by 2^-zoom, so the view’s 2^zoom cancels', () => {
        const m = stackModelMatrix(3);
        expect(m).toHaveLength(16);
        expect(m[0]).toBe(1);
        expect(m[5]).toBe(1);
        expect(m[10] * Math.pow(2, 3)).toBeCloseTo(1, 12);
        expect(m[15]).toBe(1);
        expect(m.filter((v) => v !== 0)).toHaveLength(4);
        expect(stackModelMatrix(0)[10]).toBe(1);
        expect(stackModelMatrix(NaN)[10]).toBe(1);
    });

    it('keeps a rank’s depth inside the clip range at deep zoom', () => {
        // World z 500 at zoom 20 would be 500 * 2^20 in view space without
        // the matrix; with it, exactly 500.
        const zoom = 20;
        expect(STACK_Z_SPAN * stackModelMatrix(zoom)[10] * Math.pow(2, zoom)).toBeCloseTo(STACK_Z_SPAN, 6);
    });
});

describe('extendRanks', () => {
    it('ranks points by their position and extends in place for appended rows', () => {
        const first = [pt(5), pt(9)];
        const ranks = extendRanks(null, first, 0);
        expect(ranks.get(5)).toBe(0);
        expect(ranks.get(9)).toBe(1);
        const more = [...first, pt(2)];
        const extended = extendRanks(ranks, more, first.length);
        expect(extended).toBe(ranks);
        expect(extended.get(2)).toBe(2);
        expect(extended.get(5)).toBe(0);
    });
});

import { describe, it, expect } from 'vitest';
import { createScaleFunctions } from '../transform';
import Data from '@/types/Data';

const makeData = (x: number, y: number): Data =>
    ({ x, y } as unknown as Data);

const windowSize = { width: 1000, height: 800 };
const padding = 256;

const mockData: Data[] = [
    makeData(-10, -5),
    makeData(10, 5),
    makeData(-8, -3),
    makeData(8, 3),
    makeData(0, 0),
];

describe('createScaleFunctions', () => {
    it('produces same transforms from explicit bounds as from data', () => {
        const fromData = createScaleFunctions(mockData, windowSize, padding);
        const explicitBounds = { xMin: -10, xMax: 10, yMin: -5, yMax: 5 };
        const fromBounds = createScaleFunctions(
            [],
            windowSize,
            padding,
            false,
            explicitBounds
        );

        expect(fromData.transformX(0)).toBeCloseTo(fromBounds.transformX(0), 0);
        expect(fromData.transformY(0)).toBeCloseTo(fromBounds.transformY(0), 0);
        expect(fromData.transformX(-10)).toBeCloseTo(fromBounds.transformX(-10), 0);
        expect(fromData.transformX(10)).toBeCloseTo(fromBounds.transformX(10), 0);
    });

    it('works with empty data when explicitBounds provided', () => {
        const explicitBounds = { xMin: -5, xMax: 5, yMin: -2, yMax: 2 };
        const result = createScaleFunctions(
            [],
            windowSize,
            padding,
            false,
            explicitBounds
        );
        expect(result.transformX).toBeTypeOf('function');
        expect(result.transformY).toBeTypeOf('function');
        expect(Number.isFinite(result.transformX(0))).toBe(true);
        expect(Number.isFinite(result.transformY(0))).toBe(true);
    });

    it('still works without explicitBounds (backward compat)', () => {
        const result = createScaleFunctions(mockData, windowSize, padding);
        expect(result.transformX).toBeTypeOf('function');
        expect(Number.isFinite(result.transformX(0))).toBe(true);
    });
});

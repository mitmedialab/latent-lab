import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render } from '@testing-library/react';
import React from 'react';

import RangeSlider from '@/components/shared/RangeSlider';
import { AutoplayScale } from '@/types/AutoplayScale';

const rangeInputs = (container: HTMLElement) =>
    Array.from(
        container.querySelectorAll<HTMLInputElement>('input[type="range"]')
    );

describe('RangeSlider (numeric mode)', () => {
    it('snaps a step-clipped max value onto the field max', () => {
        // ADR-075 review: a native range input only yields grid values
        // min + k*step that are <= max, so with a fractional step the
        // right-most reachable value can be one step short of max — and
        // every point parked at max (all unmapped points) would vanish.
        const min = 9.1;
        const max = 9.3;
        const step = (max - min) / 1000;
        const onChange = vi.fn();

        const { container } = render(
            <RangeSlider
                min={min}
                max={max}
                step={step}
                mode="numeric"
                labelScale={AutoplayScale.Year}
                onChange={onChange}
            />
        );
        const [, maxInput] = rangeInputs(container);

        // Simulate the browser's step-clipped value for "dragged to the
        // far right".
        fireEvent.change(maxInput, { target: { value: String(max - step) } });
        fireEvent.mouseUp(maxInput);

        expect(onChange).toHaveBeenLastCalledWith({ min, max: 9.3 });
    });

    it('snaps a step-clipped min value onto the field min', () => {
        const min = 9.1;
        const max = 9.3;
        const step = (max - min) / 1000;
        const onChange = vi.fn();

        const { container } = render(
            <RangeSlider
                min={min}
                max={max}
                step={step}
                mode="numeric"
                labelScale={AutoplayScale.Year}
                onChange={onChange}
            />
        );
        const [minInput] = rangeInputs(container);

        fireEvent.change(minInput, {
            target: { value: String(min + step / 2) },
        });
        fireEvent.mouseUp(minInput);

        expect(onChange).toHaveBeenLastCalledWith({ min: 9.1, max });
    });

    it('does not snap an integer grid value one step below max', () => {
        // Whole-number fields (and id/date mode) keep their full
        // resolution: 4 stays 4 on a 0..5 slider with step 1.
        const onChange = vi.fn();
        const { container } = render(
            <RangeSlider
                min={0}
                max={5}
                step={1}
                mode="numeric"
                labelScale={AutoplayScale.Year}
                onChange={onChange}
            />
        );
        const [, maxInput] = rangeInputs(container);

        fireEvent.change(maxInput, { target: { value: '4' } });
        fireEvent.mouseUp(maxInput);

        expect(onChange).toHaveBeenLastCalledWith({ min: 0, max: 4 });
    });

    it('lets the browser reach the bounds directly for fractional steps', () => {
        const { container } = render(
            <RangeSlider
                min={0.1}
                max={0.4}
                step={(0.4 - 0.1) / 1000}
                mode="numeric"
                labelScale={AutoplayScale.Year}
                onChange={vi.fn()}
            />
        );
        for (const input of rangeInputs(container)) {
            expect(input.getAttribute('step')).toBe('any');
        }
    });

    it('keeps the native integer step for integer grids', () => {
        const { container } = render(
            <RangeSlider
                min={0}
                max={5}
                step={1}
                mode="numeric"
                labelScale={AutoplayScale.Year}
                onChange={vi.fn()}
            />
        );
        for (const input of rangeInputs(container)) {
            expect(input.getAttribute('step')).toBe('1');
        }
    });
});

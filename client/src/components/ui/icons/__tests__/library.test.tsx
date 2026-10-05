import { describe, expect, it } from 'vitest';
import React from 'react';

import { icons } from '../library';

/** Bounding box of an SVG path that uses absolute M/L/H/V/C/Z commands
 *  (the spinner does). Control points of the ring's Béziers are symmetric,
 *  so including them keeps the centre exact. */
function absolutePathBounds(d: string) {
    const tokens = d.match(/[MLHVCZ]|-?\d*\.?\d+/g) ?? [];
    let cmd = '';
    let x = 0;
    let y = 0;
    const xs: number[] = [];
    const ys: number[] = [];
    const nums: number[] = [];
    const flush = () => {
        if (cmd === 'H') {
            nums.forEach((n) => {
                x = n;
                xs.push(x);
            });
        } else if (cmd === 'V') {
            nums.forEach((n) => {
                y = n;
                ys.push(y);
            });
        } else if (cmd === 'M' || cmd === 'L' || cmd === 'C') {
            for (let i = 0; i + 1 < nums.length; i += 2) {
                x = nums[i];
                y = nums[i + 1];
                xs.push(x);
                ys.push(y);
            }
        }
        nums.length = 0;
    };
    for (const token of tokens) {
        if (/^[MLHVCZ]$/.test(token)) {
            flush();
            cmd = token;
        } else {
            nums.push(Number(token));
        }
    }
    flush();
    return {
        minX: Math.min(...xs),
        maxX: Math.max(...xs),
        minY: Math.min(...ys),
        maxY: Math.max(...ys),
    };
}

describe('icon library', () => {
    it('draws the loading spinner centred in its viewBox so animate-spin turns it about its own axis', () => {
        const spinner = icons.loading;
        const path = spinner.content as React.ReactElement<{ d: string; strokeWidth: string }>;
        const { minX, maxX, minY, maxY } = absolutePathBounds(path.props.d);
        const half = Number(path.props.strokeWidth) / 2;
        // Stroke included, the drawing must fill the box symmetrically.
        expect([minX - half, maxX + half]).toEqual([0.5, spinner.viewBox.width - 0.5]);
        expect([minY - half, maxY + half]).toEqual([0.5, spinner.viewBox.height - 0.5]);
        expect((minX + maxX) / 2).toBe(spinner.viewBox.width / 2);
        expect((minY + maxY) / 2).toBe(spinner.viewBox.height / 2);
    });
});

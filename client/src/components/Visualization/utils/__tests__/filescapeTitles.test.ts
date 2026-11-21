import { describe, expect, it } from 'vitest';
import {
    FS_TITLE_FILL,
    FS_TITLE_FILL_DIM,
    FS_TITLE_INK,
    FS_TITLE_INK_DIM,
    FS_TITLE_RIM_DIM,
    filescapeTitleFill,
    filescapeTitleRim,
    filescapeTitleText,
} from '../filescapeTitles';

describe('filescape title pills', () => {
    it('draws a regular title as ink on white, rimmed in the cluster colour', () => {
        expect(filescapeTitleText([255, 255, 255, 255])).toEqual(FS_TITLE_INK);
        expect(filescapeTitleFill([240, 60, 140, 255])).toEqual(FS_TITLE_FILL);
        expect(filescapeTitleRim([240, 60, 140, 255])).toEqual([240, 60, 140, 255]);
    });

    it('keeps a dimmed title legible but quiet', () => {
        expect(filescapeTitleText([213, 213, 213, 213])).toEqual(FS_TITLE_INK_DIM);
        expect(filescapeTitleFill([213, 213, 213, 213])).toEqual(FS_TITLE_FILL_DIM);
        expect(filescapeTitleRim([213, 213, 213, 213])).toEqual(FS_TITLE_RIM_DIM);
    });

    it('keeps a hidden title hidden', () => {
        for (const hidden of [[0, 0, 0, 0], [240, 60, 140, 0]]) {
            expect(filescapeTitleText(hidden)[3]).toBe(0);
            expect(filescapeTitleFill(hidden)[3]).toBe(0);
            expect(filescapeTitleRim(hidden)[3]).toBe(0);
        }
    });
});

import { describe, expect, it } from 'vitest';

import {
    MAIL_CARD_COLUMNS,
    MAIL_CARD_HEIGHT,
    MAIL_CARD_SLOTS,
    MAIL_CARD_WIDTH,
    attachmentCount,
    drawMailCard,
    fitLine,
    formatCardDate,
    isMailCardDataset,
    layoutCards,
    pickCardPoints,
    senderInitial,
    wrapLines,
} from '../mailCards';

// One unit per character: widths are string lengths.
const measure = (s: string) => s.length;

describe('isMailCardDataset', () => {
    it('is filescape + an Apple Mail landscape, and nothing else', () => {
        expect(isMailCardDataset({ source_type: 'apple_mail' }, 'filescape')).toBe(true);
        // File landscapes keep their tiles and the Show Thumbnails switch.
        expect(isMailCardDataset({ source_type: 'folder' }, 'filescape')).toBe(false);
        expect(isMailCardDataset({ source_type: null }, 'filescape')).toBe(false);
        expect(isMailCardDataset(null, 'filescape')).toBe(false);
        // Other builds never draw cards, whatever the source.
        expect(isMailCardDataset({ source_type: 'apple_mail' }, 'platform')).toBe(false);
        expect(isMailCardDataset({ source_type: 'apple_mail' }, 'mirror')).toBe(false);
    });
});

describe('pickCardPoints', () => {
    const points = Array.from({ length: 10 }, (_, i) => ({ id: i, x: i, y: 0 }));

    it('returns the same array when everything fits', () => {
        expect(pickCardPoints(points, 0, 0, 10)).toBe(points);
    });

    it('keeps the points nearest the view centre', () => {
        expect(pickCardPoints(points, 9, 0, 3).map((p) => p.id)).toEqual([9, 8, 7]);
        expect(pickCardPoints(points, 4.5, 0, 2).map((p) => p.id)).toEqual([4, 5]);
    });
});

describe('layoutCards', () => {
    it('places cards row by row and sizes the texture to the rows in use', () => {
        const { mapping, width, height } = layoutCards([7, 8, 9]);
        expect(mapping['7']).toMatchObject({ x: 0, y: 0, width: MAIL_CARD_WIDTH, height: MAIL_CARD_HEIGHT });
        expect(mapping['9'].x).toBe(2 * MAIL_CARD_WIDTH);
        expect([width, height]).toEqual([3 * MAIL_CARD_WIDTH, MAIL_CARD_HEIGHT]);
    });

    it('wraps to the next row and never exceeds the slot count', () => {
        const ids = Array.from({ length: MAIL_CARD_SLOTS + 20 }, (_, i) => i);
        const { mapping, width, height } = layoutCards(ids);
        expect(Object.keys(mapping)).toHaveLength(MAIL_CARD_SLOTS);
        expect(mapping[String(MAIL_CARD_COLUMNS)]).toMatchObject({ x: 0, y: MAIL_CARD_HEIGHT });
        expect(width).toBe(MAIL_CARD_COLUMNS * MAIL_CARD_WIDTH);
        // The texture stays within 4096 px a side: ~32 MB at most.
        expect(width).toBeLessThanOrEqual(4096);
        expect(height).toBeLessThanOrEqual(2048);
    });
});

describe('card text', () => {
    it('takes the initial from the first letter or digit', () => {
        expect(senderInitial('ada example')).toBe('A');
        expect(senderInitial('"Élan" <e@example.com>')).toBe('É');
        expect(senderInitial('')).toBe('?');
        expect(senderInitial(undefined)).toBe('?');
    });

    it('counts attachments from a number or a string', () => {
        expect(attachmentCount({ id: 1, title: '', date: null, snippet: '', attachments: '3' })).toBe(3);
        expect(attachmentCount({ id: 1, title: '', date: null, snippet: '' })).toBe(0);
    });

    it('formats the date by how old it is', () => {
        const now = new Date(2026, 10, 20, 12, 0);
        expect(formatCardDate(null, now)).toBe('');
        expect(formatCardDate('not a date', now)).toBe('');
        expect(formatCardDate(new Date(2026, 2, 12, 9, 0).toISOString(), now)).not.toMatch(/2026/);
        expect(formatCardDate(new Date(2023, 2, 12, 9, 0).toISOString(), now)).toMatch(/2023/);
        expect(formatCardDate(new Date(2026, 10, 20, 9, 5).toISOString(), now)).toMatch(/9.05|09.05/);
    });

    it('clips a line with an ellipsis', () => {
        expect(fitLine(measure, 'short', 10)).toBe('short');
        expect(fitLine(measure, 'a much longer line', 8)).toBe('a much…');
    });

    it('wraps words and clips what is left on the last line', () => {
        expect(wrapLines(measure, 'one two three', 7, 3)).toEqual(['one two', 'three']);
        expect(wrapLines(measure, 'one two three four five six', 7, 2)).toEqual(['one two', 'three…']);
        expect(wrapLines(measure, '', 7, 2)).toEqual([]);
        expect(wrapLines(measure, 'unbreakablylongword', 7, 2)).toEqual(['unbrea…']);
    });
});

describe('drawMailCard', () => {
    it('paints sender, date line, subject and snippet inside its slot', () => {
        const texts: Array<{ text: string; x: number; y: number }> = [];
        const ctx: any = {
            save() {},
            restore() {},
            beginPath() {},
            rect() {},
            clip() {},
            arc() {},
            fill() {},
            fillRect() {},
            fillText: (text: string, x: number, y: number) => texts.push({ text, x, y }),
            measureText: (s: string) => ({ width: s.length * 10 }),
        };
        drawMailCard(
            ctx,
            MAIL_CARD_WIDTH,
            MAIL_CARD_HEIGHT,
            {
                id: 1,
                title: 'Quarterly plan',
                date: new Date(2023, 2, 12).toISOString(),
                snippet: 'Here is the draft we discussed.',
                sender: 'ada example',
                attachments: 2,
                read: 'no',
            },
            [10, 120, 230],
            new Date(2026, 10, 20)
        );
        const drawn = texts.map((t) => t.text);
        expect(drawn).toContain('A');
        expect(drawn).toContain('ada example');
        expect(drawn).toContain('2 attachments');
        expect(drawn).toContain('Quarterly plan');
        expect(drawn.some((t) => t.startsWith('Here is the draft'))).toBe(true);
        for (const t of texts) {
            expect(t.x).toBeGreaterThanOrEqual(MAIL_CARD_WIDTH);
            expect(t.x).toBeLessThanOrEqual(2 * MAIL_CARD_WIDTH);
            expect(t.y).toBeGreaterThan(MAIL_CARD_HEIGHT);
            expect(t.y).toBeLessThan(2 * MAIL_CARD_HEIGHT);
        }
    });
});

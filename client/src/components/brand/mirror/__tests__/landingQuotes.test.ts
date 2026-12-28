/**
 * The Mirror landing's study results keep their counts but not the
 * participants' own words: the quotes of 13- to 16-year-olds stay off the
 * public page until the study's approval explicitly covers quoting minors.
 * Pinned at source level because the landing renders canvases that jsdom
 * cannot draw.
 */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const source = readFileSync(resolve(__dirname, '..', 'Landing.tsx'), 'utf8');

describe('mirror landing study results', () => {
    it('keeps the counts', () => {
        expect(source).toMatch(/kind: 'stat',\s*n: 22,/);
        expect(source).toMatch(/kind: 'stat',\s*n: 11,/);
    });

    it('ships no participant quotation', () => {
        expect(source).not.toMatch(/\bquote: ['"]/);
        expect(source).not.toMatch(/Participant, age \d/);
    });

    it('renders a quote only when one is present', () => {
        expect(source).toMatch(/\{s\.quote && \(\s*<blockquote/);
    });
});

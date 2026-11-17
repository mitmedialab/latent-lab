import { afterEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen } from '@testing-library/react';

import FilescapeLanding from '../Landing';

/** Element children plus any text node that is more than whitespace. */
function contentNodes(el: Element): ChildNode[] {
    return Array.from(el.childNodes).filter(
        (n) =>
            n.nodeType === Node.ELEMENT_NODE ||
            (n.textContent ?? '').trim() !== ''
    );
}

describe('filescape landing', () => {
    afterEach(() => {
        vi.unstubAllEnvs();
    });

    it('credits the Latent Lab engine twice, linked only when a deployment is configured', () => {
        // The page credits the engine by name in two places (the Research
        // paragraph and the footer). With no NEXT_PUBLIC_LATENTLAB_ENGINE_URL
        // both are plain text and the sentences around them stay intact.
        vi.stubEnv('NEXT_PUBLIC_LATENTLAB_ENGINE_URL', '');
        const plain = render(<FilescapeLanding downloadUrl={null} />);
        expect(screen.queryAllByRole('link', { name: 'Latent Lab' })).toHaveLength(0);
        const sentences = [
            plain.container.querySelector('#research p'),
            plain.container.querySelector('footer span:last-of-type'),
        ];
        for (const el of sentences) {
            expect(el?.textContent).toMatch(/built on the Latent Lab engine/i);
        }
        plain.unmount();

        // With the variable set, both mentions reach that deployment.
        vi.stubEnv('NEXT_PUBLIC_LATENTLAB_ENGINE_URL', 'https://latentlab.example.com');
        render(<FilescapeLanding downloadUrl={null} />);
        const links = screen.getAllByRole('link', { name: 'Latent Lab' });
        expect(links).toHaveLength(2);
        for (const a of links) {
            expect(a).toHaveAttribute('href', 'https://latentlab.example.com');
            expect(a).toHaveAttribute('target', '_blank');
            // target=_blank without noopener leaves window.opener live.
            expect(a.getAttribute('rel')).toContain('noopener');
            // The link is the name alone — the surrounding words are not
            // swallowed into it, and no word is welded to its neighbour.
            expect(a.parentElement?.textContent).toMatch(
                /built on the Latent Lab engine/i
            );
        }
    });

    it('links the third-party notices beside the download button', () => {
        // The DMG bundles third-party software (Versity Gateway, PostgreSQL, …); the page
        // that offers it must say where the notices are.
        render(<FilescapeLanding downloadUrl={null} />);
        const link = screen.getByRole('link', { name: 'Third-party notices' });
        expect(link.getAttribute('href')).toMatch(/electron-app\/THIRD-PARTY-NOTICES\.md$/);
        expect(link.getAttribute('rel')).toContain('noopener');
    });

    it('lays every "How it works" step out as badge + one body block', () => {
        const { container } = render(<FilescapeLanding downloadUrl={null} />);
        const steps = Array.from(
            container.querySelectorAll('#how-it-works ol > li')
        );
        expect(steps).toHaveLength(3);
        for (const li of steps) {
            // The row is a two-column grid (badge | sentence). A bare text node
            // after <strong> used to become a third grid item and wrap into
            // the 28px badge column one word per line.
            const nodes = contentNodes(li);
            expect(nodes.map((n) => n.nodeType)).toEqual([
                Node.ELEMENT_NODE,
                Node.ELEMENT_NODE,
            ]);
            const [badge, body] = nodes as Element[];
            expect(badge.textContent).toMatch(/^[123]$/);
            expect(body.querySelector('strong')).not.toBeNull();
            expect((body.textContent ?? '').length).toBeGreaterThan(60);
        }
    });

    it('gives the caption chips one neutral marker, not per-chip cluster tones', () => {
        render(<FilescapeLanding downloadUrl={null} />);
        const chips = [
            'On-device embeddings',
            'Contoured by density',
            'Watches your folders',
            'Maps your Apple Mail',
        ].map((label) => screen.getByText(label));
        for (const chip of chips) {
            const marker = chip.querySelector('i');
            expect(marker).not.toBeNull();
            // The colour comes from the shared stylesheet rule only: a coloured
            // dot per chip reads as a legend for the map below, which it is not.
            expect(marker?.getAttribute('style')).toBeNull();
        }
    });

    it('is its own scroll container (the app shell hides body overflow)', () => {
        const css = readFileSync(
            resolve(__dirname, '../Landing.module.css'),
            'utf8'
        ).replace(/\/\*[\s\S]*?\*\//g, '');
        const page = css.match(/\.page\s*\{([^}]*)\}/)?.[1] ?? '';
        expect(page).toMatch(/\n\s*height:\s*100vh;/);
        expect(page).toMatch(/overflow-y:\s*auto;/);
        expect(page).not.toMatch(/min-height/);
        // Bottom padding must sit inside the viewport height, not below it.
        expect(page).toMatch(/box-sizing:\s*border-box;/);
    });

    it('keeps the nav capsule sticky over the brand glass rule', () => {
        const css = readFileSync(
            resolve(__dirname, '../Landing.module.css'),
            'utf8'
        );
        // `html[data-brand='filescape'] .fs-glass { position: relative }` is
        // (0,2,1); only a (0,2,2)+ selector in this module can keep the nav
        // pinned while the page scrolls.
        expect(css).toMatch(
            /:global\(html\[data-brand='filescape'\]\)\s+nav\.nav\s*\{[^}]*position:\s*sticky;/
        );
    });

    it('promotes both sources: folders and Apple Mail (ADR-082)', () => {
        const { container } = render(<FilescapeLanding downloadUrl={null} />);
        const titles = Array.from(container.querySelectorAll('#sources h3')).map((h) => h.textContent);
        expect(titles).toEqual(['Folders', 'Apple Mail']);
        const mail = container.querySelectorAll('#sources h3')[1].parentElement;
        // What it does, that it is read-only, and the one permission it needs.
        expect(mail?.textContent).toMatch(/one point per message/);
        expect(mail?.textContent).toMatch(/coloured by\s+the mailbox/);
        expect(mail?.textContent).toMatch(/never\s+changes your mail/);
        expect(mail?.textContent).toMatch(/Full\s+Disk Access/);
        // The lede, the first step and the privacy note name mail too.
        expect(container.querySelector('#overview p')?.textContent).toMatch(/Apple Mail/);
        expect(container.querySelector('#how-it-works li p')?.textContent).toMatch(/Apple Mail/);
        expect(container.querySelector('#privacy p')?.textContent).toMatch(/text of your messages/);
        expect(screen.getByRole('link', { name: 'Sources' }).getAttribute('href')).toBe('#sources');
    });
});

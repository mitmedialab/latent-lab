/**
 * The about sheet: the platform build gets the expanded story (research,
 * investigations, engine, publications, learn more), Algorithmic Mirror
 * its own story in the landing's words, filescape the short text. The brand is read through `useBrand`, which is
 * mocked per test.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import { BRAND_REGISTRY } from '@/lib/brand/registry';
import { MIRROR_ABOUT } from '@/lib/brand/mirror/about';
import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';
import { ABOUT_STORY } from '@/lib/brand/platform/about';
import { PUBLICATIONS } from '@/lib/brand/platform/landing';

const { brandRef } = vi.hoisted(() => ({
    brandRef: { current: 'platform' as 'platform' | 'mirror' | 'filescape' },
}));

vi.mock('@/lib/brand/BrandProvider', () => ({
    useBrand: () => BRAND_REGISTRY[brandRef.current],
}));

import InfoModal from '@/components/InfoModal';

describe('InfoModal', () => {
    beforeEach(() => {
        brandRef.current = 'platform';
    });

    it('platform: tells the full story and links every publication', () => {
        render(<InfoModal setInfoTriggerd={() => {}} />);
        expect(
            screen.getByRole('dialog', { name: 'About Latent Lab' })
        ).toBeInTheDocument();
        expect(screen.getByText(ABOUT_STORY.heading)).toBeInTheDocument();
        expect(screen.getByText(ABOUT_STORY.lead)).toBeInTheDocument();
        expect(screen.getByText('The research')).toBeInTheDocument();
        expect(screen.getByText('The engine')).toBeInTheDocument();
        expect(screen.getByText(/click upload on the home page!/)).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'About Latent Lab' })).toBeNull();
        for (const inv of ABOUT_STORY.investigations) {
            expect(screen.getByText(inv.title)).toBeInTheDocument();
        }
        for (const pub of PUBLICATIONS) {
            expect(
                screen.getByRole('link', { name: pub.title })
            ).toHaveAttribute('href', pub.href);
        }
        expect(
            screen.getByRole('link', { name: 'official project page.' })
        ).toBeInTheDocument();
    });

    it('mirror: tells its own story in the landing\'s words, none of the platform\'s', () => {
        brandRef.current = 'mirror';
        render(<InfoModal setInfoTriggerd={() => {}} />);
        const dialog = screen.getByRole('dialog', { name: 'About Algorithmic Mirror' });
        // The landing's eyebrow, headline (italic violet word) and lede.
        expect(screen.getByText(MIRROR_ABOUT.eyebrow)).toBeInTheDocument();
        const heading = screen.getByRole('heading', { level: 2 });
        expect(heading).toHaveTextContent('See the reflection of your digital diet.');
        expect(heading.querySelector('em')).toHaveTextContent('reflection');
        expect(screen.getByText(MIRROR_ABOUT.lead)).toBeInTheDocument();
        // What it is, the five stages, the three exports, privacy, links.
        expect(screen.getByText(/uses the engine of Latent Lab to reveal the hidden profiling/)).toBeInTheDocument();
        expect(screen.getByText(/constructs mirrors of algorithmic judgment/)).toBeInTheDocument();
        for (const stage of MIRROR_ABOUT.how.stages) {
            expect(screen.getByText(`${stage.name}.`)).toBeInTheDocument();
        }
        for (const entry of MIRROR_ABOUT.reads.exports) {
            expect(screen.getByText(entry.platform)).toBeInTheDocument();
            expect(screen.getByText(entry.file)).toBeInTheDocument();
        }
        expect(screen.getByText(MIRROR_ABOUT.privacy.heading)).toBeInTheDocument();
        expect(screen.getByText(/only an administrator can publish one/)).toBeInTheDocument();
        for (const link of MIRROR_ABOUT.links) {
            expect(screen.getByRole('link', { name: link.title })).toHaveAttribute('href', link.href);
        }
        // The notices the data sources require.
        expect(dialog).toHaveTextContent(MIRROR_ABOUT.tmdbNotice);
        expect(dialog).toHaveTextContent(PLATFORM_DISCLAIMER);
        // None of the generic or platform copy.
        expect(screen.queryByText(/This is Algorithmic Mirror/)).toBeNull();
        expect(screen.queryByText(/click upload on the home/)).toBeNull();
        expect(screen.queryByText(ABOUT_STORY.heading)).toBeNull();
        expect(screen.queryByText('The research')).toBeNull();
        expect(screen.queryByText('Publications')).toBeNull();
        expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
    });

    it('mirror: never says an upload becomes public (publishing is admin-only, ADR-077)', () => {
        const text = [
            ...MIRROR_ABOUT.what.paragraphs,
            ...MIRROR_ABOUT.privacy.paragraphs,
            MIRROR_ABOUT.reads.note,
        ]
            .join(' ')
            .toLowerCase();
        expect(text).not.toMatch(/will make .* public/);
        expect(text).not.toMatch(/becomes? public/);
    });

    it('filescape: keeps the short brand text, under its own head and in its own words', () => {
        brandRef.current = 'filescape';
        const { container } = render(<InfoModal setInfoTriggerd={() => {}} />);
        expect(screen.getByText(/This is filescape, a project of the/)).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 2, name: 'About filescape' })).toBeInTheDocument();
        expect(screen.getByText(BRAND_REGISTRY.filescape.tagline)).toBeInTheDocument();
        expect(container.querySelector('img')?.getAttribute('src')).toBe('/brand/filescape/glyph.svg');
        // filescape has nothing to "upload": it maps a folder in place.
        expect(screen.getByText(/choose New landscape on the home screen/)).toBeInTheDocument();
        expect(screen.queryByText(/click upload on the home/)).toBeNull();
        expect(container.textContent).not.toMatch(/Filescape/);
        expect(screen.queryByText(MIRROR_ABOUT.lead)).toBeNull();
        expect(screen.queryByText(ABOUT_STORY.heading)).toBeNull();
    });

    it('closes from the button, the backdrop and the keyboard, not from inside', () => {
        const close = vi.fn();
        render(<InfoModal setInfoTriggerd={close} />);
        fireEvent.click(screen.getByText(ABOUT_STORY.heading));
        expect(close).not.toHaveBeenCalled();

        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(close).toHaveBeenCalledWith(false);

        fireEvent.keyDown(screen.getByRole('button', { name: 'Close' }), {
            key: 'Enter',
        });
        expect(close).toHaveBeenCalledTimes(2);

        fireEvent.click(screen.getByRole('dialog').parentElement!);
        expect(close).toHaveBeenCalledTimes(3);
    });
});

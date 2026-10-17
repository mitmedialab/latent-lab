/**
 * The about sheet: the platform build gets the expanded story (research,
 * investigations, engine, publications, learn more), every other brand
 * keeps its short text. The brand is read through `useBrand`, which is
 * mocked per test.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import { BRAND_REGISTRY } from '@/lib/brand/registry';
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

    it('mirror: keeps the short brand text and none of the platform story', () => {
        brandRef.current = 'mirror';
        render(<InfoModal setInfoTriggerd={() => {}} />);
        expect(
            screen.getByText(/This is Algorithmic Mirror, a project of the/)
        ).toBeInTheDocument();
        expect(
            screen.getByText(/built on the Latent Lab engine/)
        ).toBeInTheDocument();
        expect(screen.queryByText(ABOUT_STORY.heading)).toBeNull();
        expect(screen.queryByText('The research')).toBeNull();
        expect(screen.queryByText('Publications')).toBeNull();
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

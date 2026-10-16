/**
 * The homescreen guide on the default (platform) build: the copy, the
 * demo recording slot and its fallback, and the ways it closes. The
 * brand-mocked files beside this one cover the Mirror and filescape copy.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import GuideModal from '@/components/GuideModal';
import GuideButton from '@/components/GuideModal/GuideButton';
import { GUIDE_REGISTRY, getGuide } from '@/lib/brand/guide';
import { ACTIVE_BRAND, BRAND_REGISTRY } from '@/lib/brand/registry';

describe('guide content', () => {
    it('has a guide for every brand, each with its own demo recording path', () => {
        for (const slug of Object.keys(BRAND_REGISTRY) as Array<keyof typeof BRAND_REGISTRY>) {
            const guide = getGuide(BRAND_REGISTRY[slug]);
            expect(guide.title.length).toBeGreaterThan(0);
            expect(guide.tips.length).toBeGreaterThanOrEqual(5);
            expect(guide.demo.src).toBe(`/brand/${slug}/demo.webm`);
            expect(guide.demo.poster).toBe(`/brand/${slug}/demo-poster.jpg`);
        }
    });

    it('never says an upload becomes public (publishing is admin-only, ADR-077)', () => {
        for (const guide of Object.values(GUIDE_REGISTRY)) {
            expect(guide.ownData.toLowerCase()).not.toMatch(/will make .* public/);
        }
    });

    it('filescape keeps the lower-case wordmark and never opens a sentence with it', () => {
        const guide = GUIDE_REGISTRY.filescape;
        expect(guide.title).toBe('Welcome to filescape');
        const everything = [guide.intro, guide.ownData, ...guide.tips.map((t) => t.body)].join(' ');
        expect(everything).not.toMatch(/Filescape/);
        expect(everything).not.toMatch(/(^|\. )filescape/);
    });
});

describe('GuideModal on the platform build', () => {
    it('is the platform brand', () => {
        expect(ACTIVE_BRAND.slug).toBe('platform');
    });

    it('renders the Latent Lab copy, the tips and the own-data note', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(screen.getByRole('dialog', { name: 'Welcome to Latent Lab' })).toBeInTheDocument();
        expect(screen.getByText(/clustered map with labels/)).toBeInTheDocument();
        expect(screen.getByText('Explore freely.')).toBeInTheDocument();
        expect(screen.getByText('Travel in time.')).toBeInTheDocument();
        expect(screen.getByText('Watch the demo.')).toBeInTheDocument();
        expect(screen.getByText(/set up an account and load your own data/)).toBeInTheDocument();
        expect(screen.getByText(/an administrator can publish/)).toBeInTheDocument();
        // No Mirror-only chrome on the platform.
        expect(screen.queryByText(/Not affiliated with/)).not.toBeInTheDocument();
    });

    it('hides the own-data note for tenant users', () => {
        render(<GuideModal onClose={() => {}} showOwnDataNote={false} />);
        expect(screen.queryByText(/load your own data/)).not.toBeInTheDocument();
        expect(screen.getByText('Explore freely.')).toBeInTheDocument();
    });

    it('embeds the platform demo recording with its poster', () => {
        const { container } = render(<GuideModal onClose={() => {}} />);
        const video = container.querySelector('video') as HTMLVideoElement;
        expect(video).not.toBeNull();
        expect(video.getAttribute('src')).toBe('/brand/platform/demo.webm');
        expect(video.getAttribute('poster')).toBe('/brand/platform/demo-poster.jpg');
        expect(video).toHaveAttribute('controls');
        expect(screen.getByText(/A dataset in Latent Lab/)).toBeInTheDocument();
    });

    it('swaps the player for a placeholder when the recording is missing', () => {
        const { container } = render(<GuideModal onClose={() => {}} />);
        const video = container.querySelector('video') as HTMLVideoElement;
        fireEvent.error(video);
        expect(container.querySelector('video')).toBeNull();
        expect(screen.getByRole('note')).toHaveTextContent('demo recording is not available');
    });

    it('closes from the button, the backdrop and Escape — not from inside', () => {
        const onClose = vi.fn();
        render(<GuideModal onClose={onClose} />);
        fireEvent.click(screen.getByRole('dialog'));
        expect(onClose).not.toHaveBeenCalled();
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(onClose).toHaveBeenCalledTimes(1);
        fireEvent.click(screen.getByTestId('guide-backdrop'));
        expect(onClose).toHaveBeenCalledTimes(2);
        fireEvent.keyDown(window, { key: 'Escape' });
        expect(onClose).toHaveBeenCalledTimes(3);
    });

    it('focuses the close button on open', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
    });
});

describe('GuideButton', () => {
    it('opens the guide and is labelled for assistive tech', () => {
        const onClick = vi.fn();
        render(<GuideButton onClick={onClick} />);
        const button = screen.getByRole('button', { name: 'Open the guide' });
        expect(button).toHaveAttribute('aria-haspopup', 'dialog');
        expect(button).toHaveTextContent('Guide');
        fireEvent.click(button);
        expect(onClick).toHaveBeenCalledTimes(1);
    });

    it('does nothing while disabled (backend not up yet)', () => {
        const onClick = vi.fn();
        render(<GuideButton onClick={onClick} disabled />);
        fireEvent.click(screen.getByRole('button', { name: 'Open the guide' }));
        expect(onClick).not.toHaveBeenCalled();
    });
});

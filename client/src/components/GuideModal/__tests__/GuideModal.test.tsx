/**
 * The guide on the default (platform) build: the copy, the Viewing /
 * Uploading tabs, and the ways it closes. The brand-mocked files beside
 * this one cover the Mirror and filescape copy.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import GuideModal from '@/components/GuideModal';
import GuideButton from '@/components/GuideModal/GuideButton';
import { GUIDE_REGISTRY, getGuide } from '@/lib/brand/guide';
import { ACTIVE_BRAND, BRAND_REGISTRY } from '@/lib/brand/registry';

describe('guide content', () => {
    it('has a guide for every brand, each with a viewing and an uploading section', () => {
        for (const slug of Object.keys(BRAND_REGISTRY) as Array<keyof typeof BRAND_REGISTRY>) {
            const guide = getGuide(BRAND_REGISTRY[slug]);
            expect(guide.title.length).toBeGreaterThan(0);
            expect(guide.viewing.tips.length).toBeGreaterThanOrEqual(5);
            expect(guide.uploading.tips.length).toBeGreaterThanOrEqual(3);
            expect(guide.uploading.outro?.length).toBeGreaterThan(0);
        }
    });

    it('never says an upload becomes public (publishing is admin-only, ADR-077)', () => {
        for (const guide of Object.values(GUIDE_REGISTRY)) {
            const text = [guide.uploading.intro, guide.uploading.outro, ...guide.uploading.tips.map((t) => t.body)]
                .join(' ')
                .toLowerCase();
            expect(text).not.toMatch(/will make .* public/);
            expect(text).not.toMatch(/becomes? public/);
        }
    });

    it('filescape keeps the lower-case wordmark and never opens a sentence with it', () => {
        const guide = GUIDE_REGISTRY.filescape;
        expect(guide.title).toBe('Welcome to filescape');
        const everything = [guide.viewing, guide.uploading]
            .flatMap((s) => [s.title, s.intro, s.outro ?? '', ...s.tips.map((t) => t.body)])
            .join(' ');
        expect(everything).not.toMatch(/Filescape/);
        expect(everything).not.toMatch(/(^|\. )filescape/);
    });
});

describe('GuideModal on the platform build', () => {
    it('is the platform brand', () => {
        expect(ACTIVE_BRAND.slug).toBe('platform');
    });

    it('opens on Viewing with the Latent Lab copy', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(screen.getByRole('dialog', { name: 'Welcome to Latent Lab' })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Viewing', selected: true })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Uploading', selected: false })).toBeInTheDocument();
        expect(screen.getByText(/clustered map with labels/)).toBeInTheDocument();
        expect(screen.getByText('Explore freely.')).toBeInTheDocument();
        expect(screen.getByText('Travel in time.')).toBeInTheDocument();
        expect(screen.getByText('Search by meaning.')).toBeInTheDocument();
        // No Mirror-only chrome on the platform, no recording.
        expect(screen.queryByText(/Not affiliated with/)).not.toBeInTheDocument();
        expect(document.querySelector('video')).toBeNull();
    });

    it('switches to Uploading, which explains the doors and what happens to the data', () => {
        render(<GuideModal onClose={() => {}} />);
        fireEvent.click(screen.getByRole('tab', { name: 'Uploading' }));
        expect(screen.getByRole('tab', { name: 'Uploading', selected: true })).toBeInTheDocument();
        expect(screen.getByRole('tabpanel')).toHaveTextContent('Loading your own data');
        expect(screen.getByText('Choose a source.')).toBeInTheDocument();
        expect(screen.getByText(/CSV or Google Sheet/)).toBeInTheDocument();
        expect(screen.getByText(/stay private to your account/)).toBeInTheDocument();
        expect(screen.getByText(/An administrator can publish/)).toBeInTheDocument();
        // The viewing tips are gone from the panel.
        expect(screen.queryByText('Explore freely.')).not.toBeInTheDocument();
    });

    it('can open straight on Uploading', () => {
        render(<GuideModal onClose={() => {}} initialTab="uploading" />);
        expect(screen.getByRole('tab', { name: 'Uploading', selected: true })).toBeInTheDocument();
        expect(screen.getByText('Choose a source.')).toBeInTheDocument();
    });

    it('offers no Uploading tab to tenant users', () => {
        render(<GuideModal onClose={() => {}} showUploading={false} initialTab="uploading" />);
        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
        expect(screen.queryByText('Choose a source.')).not.toBeInTheDocument();
        expect(screen.getByText('Explore freely.')).toBeInTheDocument();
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

/**
 * The guide on the Algorithmic Mirror build is the one help surface (the
 * About sheet folded into it): Downloading your data first, then Exploring
 * your mirror, then About — the export instructions, the map HUD, the
 * project and its partners, the TMDB notice and non-affiliation line.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.mirror };
});

import GuideModal from '@/components/GuideModal';
import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';

describe('GuideModal on the Mirror build', () => {
    it('has three tabs, in order, and opens on Downloading your data', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(
            screen.getByRole('dialog', { name: 'Welcome to Algorithmic Mirror' }),
        ).toBeInTheDocument();
        expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
            'Downloading your data',
            'Exploring your mirror',
            'About',
        ]);
        expect(screen.getByRole('tab', { name: 'Downloading your data' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        expect(screen.getByText(/Google Takeout/)).toBeInTheDocument();
        expect(screen.getByText('Netflix (instant).')).toBeInTheDocument();
        expect(screen.getByText(/private to your account/)).toBeInTheDocument();
        expect(screen.getByText(new RegExp(PLATFORM_DISCLAIMER.slice(0, 40)))).toBeInTheDocument();
    });

    it('explains the map HUD', () => {
        render(<GuideModal onClose={() => {}} />);
        fireEvent.click(screen.getByRole('tab', { name: 'Exploring your mirror' }));
        expect(screen.getByText('Open a cluster.')).toBeInTheDocument();
        expect(screen.getByText(/Pink is YouTube/)).toBeInTheDocument();
    });

    it('tells the project story with its partners and links', () => {
        render(<GuideModal onClose={() => {}} initialTab="about" />);
        expect(screen.getByText(/uses the engine of Latent Lab/)).toBeInTheDocument();
        expect(screen.getByText(/constructs mirrors of algorithmic judgment/)).toBeInTheDocument();
        expect(screen.getByText('Harmonise.')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Latent Lab' })).toHaveAttribute('target', '_blank');
    });

    it('drops the Downloading tab for tenant users', () => {
        render(<GuideModal onClose={() => {}} showUploading={false} />);
        expect(screen.queryByRole('tab', { name: 'Downloading your data' })).not.toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Exploring your mirror' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
    });
});

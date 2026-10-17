/**
 * The guide on the Algorithmic Mirror build: videos and platforms, the
 * export instructions, a private map, the non-affiliation line.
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
    it('talks about watch history, videos and platforms', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(
            screen.getByRole('dialog', { name: 'Welcome to Algorithmic Mirror' }),
        ).toBeInTheDocument();
        expect(screen.getByText(/takes your watch history/)).toBeInTheDocument();
        expect(screen.getByText('Open a video.')).toBeInTheDocument();
        expect(screen.getByText(/coloured by platform to begin with/)).toBeInTheDocument();
        expect(screen.getByText(PLATFORM_DISCLAIMER)).toBeInTheDocument();
    });

    it('explains the three exports and that the map is private', () => {
        render(<GuideModal onClose={() => {}} />);
        fireEvent.click(screen.getByRole('tab', { name: 'Uploading' }));
        expect(screen.getByText('Request your export.')).toBeInTheDocument();
        expect(screen.getByText(/Google Takeout/)).toBeInTheDocument();
        expect(screen.getByText(/one file per platform/)).toBeInTheDocument();
        expect(screen.getByText(/private to your account/)).toBeInTheDocument();
    });
});

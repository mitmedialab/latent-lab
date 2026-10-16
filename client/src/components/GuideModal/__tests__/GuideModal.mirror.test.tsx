/**
 * The guide on the Algorithmic Mirror build: videos and platforms, a
 * private map, the non-affiliation line, the Mirror recording.
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.mirror };
});

import GuideModal from '@/components/GuideModal';
import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';

describe('GuideModal on the Mirror build', () => {
    it('talks about watch history, videos and platforms', () => {
        const { container } = render(<GuideModal onClose={() => {}} />);
        expect(
            screen.getByRole('dialog', { name: 'Welcome to Algorithmic Mirror' }),
        ).toBeInTheDocument();
        expect(screen.getByText(/takes your watch history/)).toBeInTheDocument();
        expect(screen.getByText('Open a video.')).toBeInTheDocument();
        expect(screen.getByText(/coloured by platform to begin with/)).toBeInTheDocument();
        expect(screen.getByText(/history export from YouTube, TikTok or Netflix/)).toBeInTheDocument();
        expect(screen.getByText(/private to your account/)).toBeInTheDocument();
        expect(screen.getByText(PLATFORM_DISCLAIMER)).toBeInTheDocument();
        const video = container.querySelector('video') as HTMLVideoElement;
        expect(video.getAttribute('src')).toBe('/brand/mirror/demo.webm');
    });
});

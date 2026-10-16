/**
 * The guide on the filescape build: files on your Mac that never leave
 * it, the lower-case wordmark, the filescape recording.
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.filescape };
});

import GuideModal from '@/components/GuideModal';

describe('GuideModal on the filescape build', () => {
    it('talks about folders and files that stay on the Mac', () => {
        const { container } = render(<GuideModal onClose={() => {}} />);
        expect(screen.getByRole('dialog', { name: 'Welcome to filescape' })).toBeInTheDocument();
        expect(screen.getByText(/A folder becomes a map/)).toBeInTheDocument();
        expect(screen.getByText('Open a file.')).toBeInTheDocument();
        expect(screen.getByText(/point filescape at a folder on your Mac/)).toBeInTheDocument();
        expect(screen.getByText(/nothing leaves your machine/)).toBeInTheDocument();
        expect(screen.queryByText(/Not affiliated with/)).not.toBeInTheDocument();
        expect(screen.queryByText(/administrator/)).not.toBeInTheDocument();
        const video = container.querySelector('video') as HTMLVideoElement;
        expect(video.getAttribute('src')).toBe('/brand/filescape/demo.webm');
    });
});

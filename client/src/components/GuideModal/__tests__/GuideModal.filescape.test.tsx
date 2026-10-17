/**
 * The guide on the filescape build: files on your Mac that never leave
 * it, the lower-case wordmark.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.filescape };
});

import GuideModal from '@/components/GuideModal';

describe('GuideModal on the filescape build', () => {
    it('talks about folders and files on the Mac', () => {
        render(<GuideModal onClose={() => {}} />);
        expect(screen.getByRole('dialog', { name: 'Welcome to filescape' })).toBeInTheDocument();
        expect(screen.getByText(/A folder becomes a map/)).toBeInTheDocument();
        expect(screen.getByText('Open a file.')).toBeInTheDocument();
        expect(screen.queryByText(/Not affiliated with/)).not.toBeInTheDocument();
    });

    it('explains choosing a folder and that nothing leaves the machine', () => {
        render(<GuideModal onClose={() => {}} />);
        fireEvent.click(screen.getByRole('tab', { name: 'Uploading' }));
        expect(screen.getByText('Choose a folder.')).toBeInTheDocument();
        expect(screen.getByText(/nothing leaves your machine/)).toBeInTheDocument();
        expect(screen.queryByText(/administrator/)).not.toBeInTheDocument();
    });
});

/**
 * The map's timeline bar carries the guide: a "?" beside the About ⓘ opens
 * the GuideModal (viewing + uploading) on every brand.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import BottomNav from '@/components/BottomNav';

vi.mock('next-auth/react', () => ({
    useSession: () => ({ data: null, status: 'unauthenticated' }),
}));

vi.mock('@/lib/api', () => ({
    default: { patch: vi.fn() },
}));

describe('BottomNav guide button', () => {
    it('opens the guide beside the About button and closes it again', () => {
        render(<BottomNav maxRange={undefined} />);
        const guide = screen.getByRole('button', { name: 'Open the guide' });
        expect(guide).toHaveAttribute('aria-haspopup', 'dialog');
        expect(screen.getByRole('button', { name: 'About this map' })).toBeInTheDocument();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

        fireEvent.click(guide);
        const dialog = screen.getByRole('dialog', { name: 'Welcome to Latent Lab' });
        expect(dialog).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Viewing', selected: true })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Uploading' })).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
});

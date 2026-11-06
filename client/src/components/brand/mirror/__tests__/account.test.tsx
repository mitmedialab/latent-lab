/**
 * The Mirror account view (mirror-design/mirror-home.html #account): who is
 * signed in, the API keys with their state, and revoke confirmed inside the
 * key's row (no browser dialog).
 */
import { describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import MirrorAccount from '../Account';

const base = {
    email: 'you@example.com',
    mirrors: 2,
    keys: [
        { id: 1, name: 'Analysis notebook', prefix: 'lk_live_8fJ2', last_used_at: null, expires_at: null, revoked_at: null },
        { id: 2, name: 'Old script', prefix: 'lk_live_Qa71', last_used_at: null, expires_at: null, revoked_at: '2026-09-01T00:00:00Z' },
    ],
    loadingKeys: false,
    error: null,
    justCreated: null,
    onDismissCreated: () => {},
    onCreate: async () => {},
    onSignOut: () => {},
    onGuide: () => {},
    onAbout: () => {},
    onSettings: () => {},
};

describe('Mirror account', () => {
    it('shows the account, the mirror count and each key with its state', () => {
        render(<MirrorAccount {...base} onRevoke={async () => {}} />);
        expect(screen.getByRole('heading', { level: 1, name: 'Account' })).toBeInTheDocument();
        expect(screen.getByText('you@example.com')).toBeInTheDocument();
        expect(screen.getByText('mirrors')).toBeInTheDocument();
        expect(screen.getByText('active')).toBeInTheDocument();
        expect(screen.getByText('revoked')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    });

    it('revokes only after the confirm inside the row', async () => {
        const onRevoke = vi.fn(async () => {});
        render(<MirrorAccount {...base} onRevoke={onRevoke} />);
        fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
        expect(onRevoke).not.toHaveBeenCalled();
        const group = screen.getByRole('group', { name: 'Confirm revoke' });
        fireEvent.click(within(group).getByRole('button', { name: 'Revoke key' }));
        expect(onRevoke).toHaveBeenCalledWith(1);
    });
});

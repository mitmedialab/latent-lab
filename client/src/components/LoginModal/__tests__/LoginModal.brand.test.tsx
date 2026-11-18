/**
 * The login prompt per brand (ADR-074): the platform keeps its own modal,
 * filescape opens its sign-in card over the page. (Mirror's screen is
 * covered by brand/mirror/__tests__/signIn.test.tsx.)
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

const { brandRef } = vi.hoisted(() => ({
    brandRef: { current: 'platform' as 'platform' | 'mirror' | 'filescape' },
}));

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return {
        ...mod,
        get ACTIVE_BRAND() {
            return mod.BRAND_REGISTRY[brandRef.current];
        },
    };
});

vi.mock('next-auth/react', () => ({ signIn: vi.fn() }));
vi.mock('@/components/brand/mirror/SignIn', () => ({ default: () => null }));

import LoginModal from '@/components/LoginModal';

afterEach(() => {
    brandRef.current = 'platform';
});

const props = {
    handleCloseClick: vi.fn(),
    setLoginModalTriggered: vi.fn(),
    datasetID: null,
};

describe('LoginModal', () => {
    it('platform: the original modal, untouched', () => {
        render(<LoginModal {...props} homePageLogin />);
        expect(screen.getByRole('heading', { level: 2, name: 'Log In' })).toBeInTheDocument();
        expect(screen.getByText('Sign Up')).toBeInTheDocument();
        expect(screen.queryByTestId('filescape-sign-in')).toBeNull();
    });

    it('filescape: its own sign-in card as a dialog, closable from the home screen', () => {
        brandRef.current = 'filescape';
        render(<LoginModal {...props} homePageLogin />);
        expect(screen.getByRole('dialog', { name: 'Sign in to filescape' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Create account' })).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Log In' })).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(props.handleCloseClick).toHaveBeenCalled();
    });

    it('filescape: the map prompt offers neither sign up nor close', () => {
        brandRef.current = 'filescape';
        render(<LoginModal {...props} homePageLogin={false} />);
        expect(screen.getByRole('dialog', { name: 'Sign in to filescape' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Create account' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    });
});

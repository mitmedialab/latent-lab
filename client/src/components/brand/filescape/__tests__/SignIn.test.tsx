/**
 * The filescape sign-in card (ADR-074): one component for sign in, create
 * account, forgot password and the emailed reset link, with validation that
 * never reaches the server and the lower-case wordmark.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const signIn = vi.fn();
vi.mock('next-auth/react', () => ({ signIn: (...a: unknown[]) => signIn(...a) }));

import FilescapeSignIn from '../SignIn';

beforeEach(() => {
    signIn.mockReset();
});

describe('filescape sign in', () => {
    it('names the product with the lower-case wordmark and asks for every field', () => {
        const { container } = render(<FilescapeSignIn onSignedIn={() => {}} />);
        expect(
            screen.getByRole('heading', { level: 1, name: 'Sign in to filescape' })
        ).toBeInTheDocument();
        expect(container.textContent).not.toMatch(/Filescape|Latent Lab/);
        expect(container.querySelector('img')?.getAttribute('src')).toBe('/brand/filescape/glyph.svg');
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Fill in every field.');
        expect(signIn).not.toHaveBeenCalled();
    });

    it('signs in with the credentials provider and reports success', async () => {
        signIn.mockResolvedValue({ ok: true });
        const onSignedIn = vi.fn();
        render(<FilescapeSignIn onSignedIn={onSignedIn} />);
        fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
        fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'longenough' } });
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        await waitFor(() => expect(onSignedIn).toHaveBeenCalled());
        expect(signIn).toHaveBeenCalledWith('credentials', {
            redirect: false,
            email: 'a@b.co',
            password: 'longenough',
        });
    });

    it('says when the password is wrong', async () => {
        signIn.mockResolvedValue({ error: 'CredentialsSignin' });
        render(<FilescapeSignIn onSignedIn={() => {}} />);
        fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
        fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'nope-nope' } });
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        await waitFor(() =>
            expect(screen.getByRole('alert')).toHaveTextContent('Invalid email or password')
        );
    });

    it('switches to create account and checks the passwords match', () => {
        render(<FilescapeSignIn onSignedIn={() => {}} />);
        fireEvent.click(screen.getByRole('button', { name: 'Create account', pressed: false }));
        expect(
            screen.getByRole('heading', { level: 1, name: 'Create your account' })
        ).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
        fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'longenough' } });
        fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'different' } });
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match');
    });

    it('hides create account where the prompt never offered it, and opens forgot inline', () => {
        render(<FilescapeSignIn onSignedIn={() => {}} allowSignUp={false} />);
        expect(screen.queryByRole('button', { name: 'Create account' })).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Forgot your password?' }));
        expect(
            screen.getByRole('heading', { level: 1, name: 'Forgot your password?' })
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Send reset link' })).toBeInTheDocument();
    });

    it('opens the reset view from an emailed link, and says when the link is broken', () => {
        const { unmount } = render(
            <FilescapeSignIn onSignedIn={() => {}} reset={{ email: 'a@b.co', token: 't' }} />
        );
        expect(
            screen.getByRole('heading', { level: 1, name: 'Choose a new password' })
        ).toBeInTheDocument();
        expect(screen.getByText('a@b.co')).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'longenough' } });
        fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: 'other' } });
        fireEvent.submit(screen.getByLabelText('Confirm new password').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match');
        unmount();

        render(<FilescapeSignIn onSignedIn={() => {}} reset={{ email: '', token: '' }} />);
        expect(screen.getByText('This reset link is invalid or incomplete.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Request a new reset link' })).toBeInTheDocument();
    });

    it('as a modal it is a dialog with a close button; as a page it is neither', () => {
        const onClose = vi.fn();
        const { unmount } = render(<FilescapeSignIn overlay onClose={onClose} onSignedIn={() => {}} />);
        expect(screen.getByRole('dialog', { name: 'Sign in to filescape' })).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(onClose).toHaveBeenCalled();
        unmount();

        render(<FilescapeSignIn onSignedIn={() => {}} />);
        expect(screen.queryByRole('dialog')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    });
});

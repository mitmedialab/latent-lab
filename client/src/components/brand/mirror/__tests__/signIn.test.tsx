/**
 * The Mirror sign-in screen (mirror-design/mirror-signin.html): the switch,
 * the inline forgot view, and validation that never reaches the server.
 */
import { describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

const signIn = vi.fn();
vi.mock('next-auth/react', () => ({ signIn: (...a: unknown[]) => signIn(...a) }));

import MirrorSignIn from '../SignIn';

describe('Mirror sign in', () => {
    it('asks for every field before calling sign in', () => {
        render(<MirrorSignIn onSignedIn={() => {}} />);
        expect(screen.getByRole('heading', { level: 1, name: 'Sign in.' })).toBeInTheDocument();
        // the submit, not the switch
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Fill in every field.');
        expect(signIn).not.toHaveBeenCalled();
    });

    it('switches to sign up and checks the passwords match', () => {
        render(<MirrorSignIn onSignedIn={() => {}} />);
        fireEvent.click(screen.getByRole('button', { name: 'Sign up', pressed: false }));
        expect(screen.getByRole('heading', { level: 1, name: 'Sign up.' })).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
        fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: 'longenough' } });
        fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'different' } });
        fireEvent.submit(screen.getByLabelText('Email').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match');
    });

    it('hides sign up where the prompt never offered it, and opens forgot inline', () => {
        render(<MirrorSignIn onSignedIn={() => {}} allowSignUp={false} />);
        expect(screen.queryByRole('button', { name: 'Sign up' })).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Forgot your password?' }));
        expect(screen.getByRole('heading', { level: 1, name: 'Forgot your password?' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Send reset link' })).toBeInTheDocument();
    });

    it('opens the reset view from an emailed link, and says when the link is broken', () => {
        const { unmount } = render(<MirrorSignIn onSignedIn={() => {}} reset={{ email: 'a@b.co', token: 't' }} />);
        expect(screen.getByRole('heading', { level: 1, name: 'Choose a new password.' })).toBeInTheDocument();
        expect(screen.getByText('a@b.co')).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText(/^New password/), { target: { value: 'longenough' } });
        fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: 'other' } });
        fireEvent.submit(screen.getByLabelText('Confirm new password').closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match');
        unmount();

        render(<MirrorSignIn onSignedIn={() => {}} reset={{ email: '', token: '' }} />);
        expect(screen.getByText('This reset link is invalid or incomplete.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Request a new reset link' })).toBeInTheDocument();
    });
});

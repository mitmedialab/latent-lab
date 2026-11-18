'use client';

import { useRef, useState } from 'react';
import { signIn } from 'next-auth/react';

import { BASE_URL } from '@/constants';
import styles from './SignIn.module.css';

/**
 * filescape sign in (ADR-074): the New Landscape sheet's voice — the app
 * glyph, a centred title, one glass card on the gradient wash — for the
 * account screens. One component covers sign in, create account, forgot
 * password and the emailed reset link, so `/login`, `/forgot-password`,
 * `/reset-password` and `LoginModal` all open the same card.
 *
 * The requests are exactly the platform's (NextAuth credentials,
 * POST /v1/auth/register then sign in, POST /v1/auth/password/reset-request,
 * POST /v1/auth/password/reset); nothing new reaches the server.
 *
 * `overlay` is the LoginModal use: the card floats over a light scrim on
 * top of the page. `allowSignUp` is false where the modal never offered
 * sign up (the map's dataset prompt).
 */

type View =
    | 'sign-in'
    | 'sign-up'
    | 'forgot'
    | 'forgot-sent'
    | 'reset'
    | 'reset-done'
    | 'reset-broken';

// Titles are phrased so the lower-case wordmark never opens one.
const TITLES: Record<View, string> = {
    'sign-in': 'Sign in to filescape',
    'sign-up': 'Create your account',
    forgot: 'Forgot your password?',
    'forgot-sent': 'Check your email',
    reset: 'Choose a new password',
    'reset-done': 'Password updated',
    'reset-broken': 'Choose a new password',
};

const SUBS: Partial<Record<View, string>> = {
    'sign-in': 'Your account lives on this Mac, with your landscapes.',
    'sign-up': 'The account is stored on this Mac, with your landscapes.',
    forgot: 'Enter your email and a reset link will be sent to it.',
};

export interface FilescapeSignInProps {
    /** Called once a session exists. */
    onSignedIn: () => void;
    /** Shows a close button when given (the modal use). */
    onClose?: () => void;
    allowSignUp?: boolean;
    /** Float the card over the page (the LoginModal use). */
    overlay?: boolean;
    /** /reset-password: the emailed link's address and token. */
    reset?: { email: string; token: string };
    /** /forgot-password opens straight on the forgot view. */
    startOnForgot?: boolean;
}

const emailOk = (v: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v);

export default function FilescapeSignIn({
    onSignedIn,
    onClose,
    allowSignUp = true,
    overlay,
    reset,
    startOnForgot,
}: FilescapeSignInProps) {
    const [view, setView] = useState<View>(
        reset
            ? reset.email && reset.token
                ? 'reset'
                : 'reset-broken'
            : startOnForgot
              ? 'forgot'
              : 'sign-in',
    );
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [confirm, setConfirm] = useState('');
    const [error, setError] = useState('');
    const [errorLink, setErrorLink] = useState<{ label: string; to: View } | null>(null);
    const [invalid, setInvalid] = useState<string[]>([]);
    const [busy, setBusy] = useState(false);
    const heading = useRef<HTMLHeadingElement>(null);

    const go = (next: View) => {
        setView(next);
        setError('');
        setErrorLink(null);
        setInvalid([]);
        setPassword('');
        setConfirm('');
        heading.current?.focus({ preventScroll: true });
    };

    const fail = (
        msg: string,
        fields: string[] = [],
        link: { label: string; to: View } | null = null,
    ) => {
        setError(msg);
        setInvalid(fields);
        setErrorLink(link);
    };

    /** Client-side checks; true when the form must not be sent. */
    const blank = (fields: Record<string, string>, checkEmail = true) => {
        const empty = Object.entries(fields)
            .filter(([, v]) => !v.trim())
            .map(([k]) => k);
        if (empty.length) {
            fail('Fill in every field.', empty);
            return true;
        }
        if (checkEmail && !emailOk(email.trim())) {
            fail('Enter a valid email address.', ['email']);
            return true;
        }
        return false;
    };

    const passwordsBad = () => {
        if (password !== confirm) {
            fail('Passwords do not match', ['confirm']);
            return true;
        }
        if (password.length < 8) {
            fail('Password must be at least 8 characters long', ['password']);
            return true;
        }
        return false;
    };

    const submitSignIn = async (e: React.FormEvent) => {
        e.preventDefault();
        fail('');
        if (blank({ email, password })) return;
        setBusy(true);
        try {
            const result = await signIn('credentials', { redirect: false, email, password });
            if (result?.error) {
                setPassword('');
                fail('Invalid email or password', ['email', 'password']);
            } else {
                onSignedIn();
            }
        } catch (err) {
            console.error('Login error:', err);
            fail('An error occurred during sign in');
        } finally {
            setBusy(false);
        }
    };

    const submitSignUp = async (e: React.FormEvent) => {
        e.preventDefault();
        fail('');
        if (blank({ email, password, confirm })) return;
        if (passwordsBad()) return;
        setBusy(true);
        try {
            const response = await fetch(`${BASE_URL}/v1/auth/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email, password }),
            });
            if (!response.ok) {
                const data = await response.json().catch(() => ({}));
                fail(
                    typeof data.detail === 'string' ? data.detail : 'Registration failed',
                    ['email'],
                );
                return;
            }
            const result = await signIn('credentials', { redirect: false, email, password });
            if (result?.error) fail('Registration successful, but sign in failed');
            else onSignedIn();
        } catch (err) {
            console.error('Registration error:', err);
            fail('An error occurred during registration');
        } finally {
            setBusy(false);
        }
    };

    const submitForgot = async (e: React.FormEvent) => {
        e.preventDefault();
        fail('');
        if (blank({ email })) return;
        setBusy(true);
        try {
            const response = await fetch(`${BASE_URL}/v1/auth/password/reset-request`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email }),
            });
            if (response.ok) go('forgot-sent');
            else fail('Something went wrong. Please try again.');
        } catch (err) {
            console.error('Password reset request error:', err);
            fail('Something went wrong. Please try again.');
        } finally {
            setBusy(false);
        }
    };

    const submitReset = async (e: React.FormEvent) => {
        e.preventDefault();
        fail('');
        if (blank({ password, confirm }, false)) return;
        if (passwordsBad()) return;
        setBusy(true);
        try {
            const response = await fetch(`${BASE_URL}/v1/auth/password/reset`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    email: reset?.email,
                    token: reset?.token,
                    new_password: password,
                }),
            });
            if (response.ok) go('reset-done');
            else if (response.status === 400)
                fail(
                    'This reset link is invalid or has expired. Please request a new one.',
                    [],
                    { label: 'Request a new link', to: 'forgot' },
                );
            else fail('Something went wrong. Please try again.');
        } catch (err) {
            console.error('Password reset error:', err);
            fail('Something went wrong. Please try again.');
        } finally {
            setPassword('');
            setConfirm('');
            setBusy(false);
        }
    };

    const field = (
        id: string,
        label: string,
        value: string,
        set: (v: string) => void,
        type: 'email' | 'password',
        hint?: string,
    ) => (
        <div className={styles.field}>
            <label htmlFor={`fs-${id}`}>{label}</label>
            <input
                id={`fs-${id}`}
                type={type}
                value={value}
                placeholder={type === 'email' ? 'you@example.com' : undefined}
                autoComplete={
                    type === 'email'
                        ? 'email'
                        : view === 'sign-in'
                          ? 'current-password'
                          : 'new-password'
                }
                aria-invalid={invalid.includes(id) ? true : undefined}
                aria-describedby={hint ? `fs-${id}-hint` : undefined}
                onChange={(e) => {
                    set(e.target.value);
                    if (invalid.includes(id)) setInvalid((v) => v.filter((x) => x !== id));
                }}
            />
            {hint && (
                <span id={`fs-${id}-hint`} className={styles.hint}>
                    {hint}
                </span>
            )}
        </div>
    );

    const msg = error ? (
        <p className={styles.error} role="alert">
            {error}
            {errorLink && (
                <>
                    {' '}
                    <button type="button" className={styles.link} onClick={() => go(errorLink.to)}>
                        {errorLink.label}
                    </button>
                </>
            )}
        </p>
    ) : null;

    const submit = (label: string, busyLabel: string) => (
        <button type="submit" className={`fs-btn-accent ${styles.submit}`} disabled={busy}>
            {busy ? busyLabel : label}
        </button>
    );

    const backToSignIn = (
        <button type="button" className={styles.link} onClick={() => go('sign-in')}>
            Back to sign in
        </button>
    );

    return (
        <div
            className={`${styles.screen}${overlay ? ` ${styles.overlay}` : ''}`}
            data-testid="filescape-sign-in"
        >
            {!overlay && <div className="fs-wash" />}
            <section
                className={`${styles.column}${overlay ? ` ${styles.sheet}` : ''}`}
                role={overlay ? 'dialog' : undefined}
                aria-modal={overlay ? true : undefined}
                aria-labelledby="fs-signin-h"
            >
                {onClose && (
                    <button
                        type="button"
                        className={styles.close}
                        onClick={onClose}
                        aria-label="Close"
                    >
                        ×
                    </button>
                )}
                <header className={styles.head}>
                    <img
                        className={styles.appIcon}
                        src="/brand/filescape/glyph.svg"
                        alt=""
                        width={52}
                        height={52}
                    />
                    <h1 ref={heading} tabIndex={-1} id="fs-signin-h" className={styles.title}>
                        {TITLES[view]}
                    </h1>
                    {view === 'reset' && reset?.email ? (
                        <p className={styles.sub}>
                            For <b>{reset.email}</b>
                        </p>
                    ) : (
                        SUBS[view] && <p className={styles.sub}>{SUBS[view]}</p>
                    )}
                </header>

                <div className={`${overlay ? '' : 'fs-glass '}${styles.card}`}>
                    {(view === 'sign-in' || view === 'sign-up') && allowSignUp && (
                        <div className={styles.seg} role="group" aria-label="Account">
                            <button
                                type="button"
                                aria-pressed={view === 'sign-in'}
                                onClick={() => go('sign-in')}
                            >
                                Sign in
                            </button>
                            <button
                                type="button"
                                aria-pressed={view === 'sign-up'}
                                onClick={() => go('sign-up')}
                            >
                                Create account
                            </button>
                        </div>
                    )}

                    {view === 'sign-in' && (
                        <form onSubmit={submitSignIn} noValidate>
                            {field('email', 'Email', email, setEmail, 'email')}
                            {field('password', 'Password', password, setPassword, 'password')}
                            {msg}
                            {submit('Sign In', 'Signing in…')}
                            <p className={styles.foot}>
                                <button
                                    type="button"
                                    className={styles.link}
                                    onClick={() => go('forgot')}
                                >
                                    Forgot your password?
                                </button>
                            </p>
                        </form>
                    )}

                    {view === 'sign-up' && (
                        <form onSubmit={submitSignUp} noValidate>
                            {field('email', 'Email', email, setEmail, 'email')}
                            {field(
                                'password',
                                'Password',
                                password,
                                setPassword,
                                'password',
                                'At least 8 characters',
                            )}
                            {field('confirm', 'Confirm password', confirm, setConfirm, 'password')}
                            {msg}
                            {submit('Create Account', 'Creating…')}
                        </form>
                    )}

                    {view === 'forgot' && (
                        <form onSubmit={submitForgot} noValidate>
                            {field('email', 'Email', email, setEmail, 'email')}
                            {msg}
                            {submit('Send reset link', 'Sending…')}
                            <p className={styles.foot}>{backToSignIn}</p>
                        </form>
                    )}

                    {view === 'forgot-sent' && (
                        <div className={styles.note}>
                            <p>
                                If your email is registered, you will receive a password reset
                                link shortly. The link expires in 1 hour.
                            </p>
                            <p className={styles.foot}>{backToSignIn}</p>
                        </div>
                    )}

                    {view === 'reset' && (
                        <form onSubmit={submitReset} noValidate>
                            {field(
                                'password',
                                'New password',
                                password,
                                setPassword,
                                'password',
                                'At least 8 characters',
                            )}
                            {field(
                                'confirm',
                                'Confirm new password',
                                confirm,
                                setConfirm,
                                'password',
                            )}
                            {msg}
                            {submit('Reset password', 'Resetting…')}
                        </form>
                    )}

                    {view === 'reset-done' && (
                        <div className={styles.note}>
                            <p>
                                Your password has been reset. You can now sign in with your new
                                password.
                            </p>
                            <p className={styles.foot}>
                                <button
                                    type="button"
                                    className={styles.link}
                                    onClick={() => go('sign-in')}
                                >
                                    Go to sign in
                                </button>
                            </p>
                        </div>
                    )}

                    {view === 'reset-broken' && (
                        <div className={styles.note}>
                            <p className={styles.error} role="alert">
                                This reset link is invalid or incomplete.
                            </p>
                            <p className={styles.foot}>
                                <button
                                    type="button"
                                    className={styles.link}
                                    onClick={() => go('forgot')}
                                >
                                    Request a new reset link
                                </button>
                            </p>
                        </div>
                    )}
                </div>
            </section>
        </div>
    );
}

'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { signIn } from 'next-auth/react';

import { BASE_URL } from '@/constants';
import { startHeroMirror } from './landingCanvas';
import styles from './SignIn.module.css';

/**
 * Algorithmic Mirror sign in (ADR-074), after mirror-design/mirror-signin.html:
 * the growing mirror across the page, the heading left, a glass form tile
 * right with a Sign in / Sign up switch and an inline "Forgot your
 * password?". The requests are the LoginModal's (NextAuth credentials,
 * POST /v1/auth/register then sign in) and the forgot-password page's
 * (POST /v1/auth/password/reset-request), so nothing new reaches the server.
 *
 * Rendered by /login on the Mirror build, and by LoginModal on Mirror so
 * the home and map prompts open the same screen. `allowSignUp` is false
 * where the modal never offered sign up (the map's dataset prompt).
 */

type View =
    | 'sign-in'
    | 'sign-up'
    | 'forgot'
    | 'forgot-sent'
    | 'reset'
    | 'reset-done'
    | 'reset-broken';

const TITLES: Record<View, string> = {
    'sign-in': 'Sign in.',
    'sign-up': 'Sign up.',
    forgot: 'Forgot your password?',
    'forgot-sent': 'Forgot your password?',
    reset: 'Choose a new password.',
    'reset-done': 'Choose a new password.',
    'reset-broken': 'Choose a new password.',
};

export interface MirrorSignInProps {
    /** Called once a session exists. */
    onSignedIn: () => void;
    /** Shown as a Close link in the header when given (the modal use). */
    onClose?: () => void;
    allowSignUp?: boolean;
    /** Fixed full-screen layer over the page (the LoginModal use). */
    overlay?: boolean;
    /** /reset-password: the emailed link's address and token. Opens the
     *  reset view, or the broken-link view when either is missing. */
    reset?: { email: string; token: string };
    /** /forgot-password opens straight on the forgot view. */
    startOnForgot?: boolean;
}

const emailOk = (v: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v);

export default function MirrorSignIn({
    onSignedIn,
    onClose,
    allowSignUp = true,
    overlay,
    reset,
    startOnForgot,
}: MirrorSignInProps) {
    const [view, setView] = useState<View>(
        reset
            ? reset.email && reset.token
                ? 'reset'
                : 'reset-broken'
            : startOnForgot
              ? 'forgot'
              : 'sign-in'
    );
    const [errorLink, setErrorLink] = useState<{
        label: string;
        to: View;
    } | null>(null);
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [confirm, setConfirm] = useState('');
    const [error, setError] = useState('');
    const [invalid, setInvalid] = useState<string[]>([]);
    const [busy, setBusy] = useState(false);
    const bg = useRef<HTMLCanvasElement>(null);
    const heading = useRef<HTMLHeadingElement>(null);

    useEffect(() => {
        const cv = bg.current;
        if (!cv || !cv.getContext?.('2d')) return;
        return startHeroMirror(cv, { fullBleed: true });
    }, []);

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
        link: { label: string; to: View } | null = null
    ) => {
        setError(msg);
        setInvalid(fields);
        setErrorLink(link);
    };

    const blank = (fields: Record<string, string>) => {
        const empty = Object.entries(fields)
            .filter(([, v]) => !v.trim())
            .map(([k]) => k);
        if (empty.length) {
            fail('Fill in every field.', empty);
            return true;
        }
        if (!emailOk(email.trim())) {
            fail('Enter a valid email address.', ['email']);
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
            const result = await signIn('credentials', {
                redirect: false,
                email,
                password,
            });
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
        if (password !== confirm)
            return fail('Passwords do not match', ['confirm']);
        if (password.length < 8)
            return fail('Password must be at least 8 characters long', [
                'password',
            ]);
        setBusy(true);
        try {
            const response = await fetch(`${BASE_URL}/v1/auth/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email, password }),
            });
            if (!response.ok) {
                const data = await response.json().catch(() => ({}));
                fail(data.detail || 'Registration failed', ['email']);
                return;
            }
            const result = await signIn('credentials', {
                redirect: false,
                email,
                password,
            });
            if (result?.error)
                fail('Registration successful, but sign in failed');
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
            const response = await fetch(
                `${BASE_URL}/v1/auth/password/reset-request`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ email }),
                }
            );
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
        const empty = Object.entries({ password, confirm })
            .filter(([, v]) => !v.trim())
            .map(([k]) => k);
        if (empty.length) return fail('Fill in every field.', empty);
        if (password !== confirm)
            return fail('Passwords do not match', ['confirm']);
        if (password.length < 8)
            return fail('Password must be at least 8 characters long', [
                'password',
            ]);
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
                    {
                        label: 'Request a new link',
                        to: 'forgot',
                    }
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
        type: string,
        hint?: string
    ) => (
        <div className={styles.field}>
            <label htmlFor={`mi-${id}`}>
                {label}
                {hint && <span>{hint}</span>}
            </label>
            <input
                id={`mi-${id}`}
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
                onChange={(e) => {
                    set(e.target.value);
                    if (invalid.includes(id))
                        setInvalid((v) => v.filter((x) => x !== id));
                }}
            />
        </div>
    );

    const msg = error ? (
        <p className={styles.msg} role="alert">
            <span>
                {error}
                {errorLink && (
                    <>
                        {' '}
                        <button
                            type="button"
                            className={styles.tlink}
                            onClick={() => go(errorLink.to)}
                        >
                            {errorLink.label}
                        </button>
                    </>
                )}
            </span>
        </p>
    ) : null;

    return (
        <div
            className={`${styles.screen}${overlay ? ` ${styles.overlay}` : ''}`}
        >
            <div className={styles.bg} aria-hidden>
                <canvas ref={bg} />
            </div>
            <div className={styles.page}>
                <header className={styles.top}>
                    <div className={styles.crumb}>
                        <Link href="/" className={styles.brand}>
                            Algorithmic Mirror
                        </Link>
                    </div>
                    {onClose && (
                        <button
                            type="button"
                            className={styles.close}
                            onClick={onClose}
                        >
                            Close
                        </button>
                    )}
                </header>

                <div className={styles.body}>
                    <main className={styles.stage}>
                        <div className={styles.side}>
                            <div className={styles.lead}>
                                <h1 ref={heading} tabIndex={-1} id="mi-h">
                                    {TITLES[view]}
                                </h1>
                                {view === 'reset' && reset?.email && (
                                    <p>
                                        For <b>{reset.email}</b>
                                    </p>
                                )}
                            </div>
                        </div>
                        <div className={styles.work}>
                            <section
                                className={styles.tile}
                                aria-labelledby="mi-h"
                            >
                                {(view === 'sign-in' || view === 'sign-up') &&
                                    allowSignUp && (
                                        <div
                                            className={styles.seg}
                                            role="group"
                                            aria-label="Account"
                                        >
                                            <button
                                                type="button"
                                                aria-pressed={
                                                    view === 'sign-in'
                                                }
                                                onClick={() => go('sign-in')}
                                            >
                                                Sign in
                                            </button>
                                            <button
                                                type="button"
                                                aria-pressed={
                                                    view === 'sign-up'
                                                }
                                                onClick={() => go('sign-up')}
                                            >
                                                Sign up
                                            </button>
                                        </div>
                                    )}

                                {view === 'sign-in' && (
                                    <form onSubmit={submitSignIn} noValidate>
                                        {field(
                                            'email',
                                            'Email',
                                            email,
                                            setEmail,
                                            'email'
                                        )}
                                        {field(
                                            'password',
                                            'Password',
                                            password,
                                            setPassword,
                                            'password'
                                        )}
                                        <div className={styles.rowLink}>
                                            <button
                                                type="button"
                                                className={styles.tlink}
                                                onClick={() => go('forgot')}
                                            >
                                                Forgot your password?
                                            </button>
                                        </div>
                                        {msg}
                                        <button
                                            className={`${styles.pill} ${styles.solid} ${styles.wide}`}
                                            type="submit"
                                            disabled={busy}
                                        >
                                            {busy ? 'Signing in…' : 'Sign in'}
                                        </button>
                                    </form>
                                )}

                                {view === 'sign-up' && (
                                    <form onSubmit={submitSignUp} noValidate>
                                        {field(
                                            'email',
                                            'Email',
                                            email,
                                            setEmail,
                                            'email'
                                        )}
                                        {field(
                                            'password',
                                            'Password',
                                            password,
                                            setPassword,
                                            'password',
                                            '8+ characters'
                                        )}
                                        {field(
                                            'confirm',
                                            'Confirm password',
                                            confirm,
                                            setConfirm,
                                            'password'
                                        )}
                                        {msg}
                                        <button
                                            className={`${styles.pill} ${styles.solid} ${styles.wide}`}
                                            type="submit"
                                            disabled={busy}
                                        >
                                            {busy ? 'Signing up…' : 'Sign up'}
                                        </button>
                                    </form>
                                )}

                                {view === 'forgot' && (
                                    <form onSubmit={submitForgot} noValidate>
                                        {field(
                                            'email',
                                            'Email',
                                            email,
                                            setEmail,
                                            'email'
                                        )}
                                        {msg}
                                        <button
                                            className={`${styles.pill} ${styles.solid} ${styles.wide}`}
                                            type="submit"
                                            disabled={busy}
                                        >
                                            {busy
                                                ? 'Sending…'
                                                : 'Send reset link'}
                                        </button>
                                        <button
                                            type="button"
                                            className={`${styles.tlink} ${styles.back}`}
                                            onClick={() => go('sign-in')}
                                        >
                                            Back to sign in
                                        </button>
                                    </form>
                                )}

                                {view === 'reset' && (
                                    <form onSubmit={submitReset} noValidate>
                                        {field(
                                            'password',
                                            'New password',
                                            password,
                                            setPassword,
                                            'password',
                                            '8+ characters'
                                        )}
                                        {field(
                                            'confirm',
                                            'Confirm new password',
                                            confirm,
                                            setConfirm,
                                            'password'
                                        )}
                                        {msg}
                                        <button
                                            className={`${styles.pill} ${styles.solid} ${styles.wide}`}
                                            type="submit"
                                            disabled={busy}
                                        >
                                            {busy
                                                ? 'Resetting…'
                                                : 'Reset password'}
                                        </button>
                                    </form>
                                )}

                                {view === 'reset-done' && (
                                    <div className={styles.done} role="status">
                                        <span className={styles.tick}>
                                            <svg
                                                width="22"
                                                height="22"
                                                viewBox="0 0 12 12"
                                                aria-hidden
                                            >
                                                <path
                                                    d="M2 6.4 L4.8 9 L10 3"
                                                    stroke="#000"
                                                    strokeWidth="1.6"
                                                    fill="none"
                                                    strokeLinecap="round"
                                                    strokeLinejoin="round"
                                                />
                                            </svg>
                                        </span>
                                        <p>
                                            Your password has been reset. You
                                            can now sign in with your new
                                            password.
                                        </p>
                                        <button
                                            type="button"
                                            className={`${styles.pill} ${styles.solid}`}
                                            onClick={() => go('sign-in')}
                                        >
                                            Go to sign in
                                        </button>
                                    </div>
                                )}

                                {view === 'reset-broken' && (
                                    <div className={styles.done} role="status">
                                        <p className={styles.msg}>
                                            This reset link is invalid or
                                            incomplete.
                                        </p>
                                        <button
                                            type="button"
                                            className={`${styles.pill} ${styles.solid}`}
                                            onClick={() => go('forgot')}
                                        >
                                            Request a new reset link
                                        </button>
                                    </div>
                                )}

                                {view === 'forgot-sent' && (
                                    <div className={styles.done} role="status">
                                        <span className={styles.tick}>
                                            <svg
                                                width="22"
                                                height="22"
                                                viewBox="0 0 12 12"
                                                aria-hidden
                                            >
                                                <path
                                                    d="M2 6.4 L4.8 9 L10 3"
                                                    stroke="#000"
                                                    strokeWidth="1.6"
                                                    fill="none"
                                                    strokeLinecap="round"
                                                    strokeLinejoin="round"
                                                />
                                            </svg>
                                        </span>
                                        <p>
                                            If your email is registered, you
                                            will receive a password reset link
                                            shortly. The link expires in 1 hour.
                                        </p>
                                        <button
                                            type="button"
                                            className={styles.tlink}
                                            onClick={() => go('sign-in')}
                                        >
                                            Back to sign in
                                        </button>
                                    </div>
                                )}
                            </section>
                        </div>
                    </main>
                </div>
            </div>
        </div>
    );
}

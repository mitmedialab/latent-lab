'use client';

import Link from 'next/link';
import { useState, type ReactNode } from 'react';

import Atmosphere from './Atmosphere';
import styles from './Home.module.css';

/**
 * Algorithmic Mirror account (ADR-074), the "#account" view of
 * mirror-design/mirror-home.html: who is signed in, how many mirrors, Manage
 * mirrors / Sign out, the API keys (create, reveal once, revoke with the
 * confirm inside the row) and AI settings. Presentation only: /account owns
 * the requests (the same /v1/auth/api-keys calls it always made).
 */

export interface MirrorApiKey {
    id: number;
    name: string;
    prefix: string;
    last_used_at: string | null;
    expires_at: string | null;
    revoked_at: string | null;
}

export interface MirrorAccountProps {
    email: string | null | undefined;
    mirrors: number | null;
    keys: MirrorApiKey[];
    loadingKeys: boolean;
    error: string | null;
    justCreated: { key: string; prefix: string } | null;
    onDismissCreated: () => void;
    onCreate: (name: string, expiresInDays: number | null) => Promise<void>;
    onRevoke: (id: number) => Promise<void>;
    onSignOut: () => void;
    onGuide: () => void;
    onAbout: () => void;
    onSettings: () => void;
    children?: ReactNode;
}

const day = (iso: string | null) =>
    iso
        ? new Date(iso).toLocaleDateString('en-US', {
              day: 'numeric',
              month: 'short',
              year: 'numeric',
          })
        : null;

export default function MirrorAccount(p: MirrorAccountProps) {
    const [creating, setCreating] = useState(false);
    const [busy, setBusy] = useState(false);
    const [name, setName] = useState('');
    const [days, setDays] = useState(365);
    const [never, setNever] = useState(false);
    const [confirmId, setConfirmId] = useState<number | null>(null);
    const [copied, setCopied] = useState(false);

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!name.trim() || busy) return;
        setBusy(true);
        try {
            await p.onCreate(
                name.trim(),
                never ? null : Math.max(1, days || 365)
            );
            setCreating(false);
            setName('');
            setDays(365);
            setNever(false);
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className={styles.screen}>
            <Atmosphere />
            <div className={styles.page}>
                <header className={styles.top}>
                    <div className={styles.crumb}>
                        <Link href="/" className={styles.brand}>
                            Algorithmic Mirror
                        </Link>
                    </div>
                    <nav className={styles.links} aria-label="Site">
                        <button
                            type="button"
                            className={styles.opt}
                            onClick={p.onGuide}
                        >
                            Guide
                        </button>
                        <button
                            type="button"
                            className={styles.opt}
                            onClick={p.onAbout}
                        >
                            About
                        </button>
                    </nav>
                </header>

                <div className={styles.body}>
                    <main className={styles.stage}>
                        <div className={styles.titleRow}>
                            <div className={styles.lead}>
                                <h1>Account</h1>
                            </div>
                        </div>
                        <div className={styles.acct}>
                            <section
                                className={`${styles.glass} ${styles.w} ${styles.who}`}
                                aria-label="Signed in"
                            >
                                <span className={styles.cap}>Signed in as</span>
                                <p className={styles.email}>{p.email || '—'}</p>
                                {p.mirrors !== null && (
                                    <div className={styles.stat}>
                                        <div>
                                            <b>{p.mirrors}</b>
                                            <span className={styles.cap}>
                                                {p.mirrors === 1
                                                    ? 'mirror'
                                                    : 'mirrors'}
                                            </span>
                                        </div>
                                    </div>
                                )}
                                <div className={styles.acts}>
                                    <Link
                                        href="/app"
                                        className={`${styles.pill} ${styles.sm}`}
                                    >
                                        Manage mirrors
                                    </Link>
                                    <button
                                        type="button"
                                        className={`${styles.pill} ${styles.sm}`}
                                        onClick={p.onSignOut}
                                    >
                                        Sign out
                                    </button>
                                </div>
                            </section>

                            <section
                                className={`${styles.glass} ${styles.w} ${styles.keys}`}
                                aria-labelledby="h-keys"
                            >
                                <div className={styles.keysHead}>
                                    <h2 id="h-keys">API keys</h2>
                                    {!creating && (
                                        <button
                                            type="button"
                                            className={`${styles.pill} ${styles.sm}`}
                                            onClick={() => setCreating(true)}
                                        >
                                            New key
                                        </button>
                                    )}
                                </div>

                                {p.error && (
                                    <p className={styles.msg} role="alert">
                                        {p.error}
                                    </p>
                                )}

                                {/* the reveal slot keeps its place in the tile's grid, as in the mock */}
                                <div>
                                    {p.justCreated && (
                                        <div
                                            className={styles.reveal}
                                            role="group"
                                            aria-labelledby="rv-h"
                                        >
                                            <b id="rv-h">
                                                Copy your new key now. It
                                                won&rsquo;t be shown again.
                                            </b>
                                            <div className={styles.copy}>
                                                <input
                                                    readOnly
                                                    value={p.justCreated.key}
                                                    aria-label="New API key"
                                                    onFocus={(e) =>
                                                        e.target.select()
                                                    }
                                                />
                                                <button
                                                    type="button"
                                                    className={`${styles.pill} ${styles.sm} ${styles.solid}`}
                                                    onClick={async () => {
                                                        try {
                                                            await navigator.clipboard.writeText(
                                                                p.justCreated!
                                                                    .key
                                                            );
                                                            setCopied(true);
                                                        } catch {
                                                            /* the key stays selectable in the field */
                                                        }
                                                    }}
                                                >
                                                    {copied ? 'Copied' : 'Copy'}
                                                </button>
                                            </div>
                                            <div className={styles.acts}>
                                                <button
                                                    type="button"
                                                    className={`${styles.pill} ${styles.sm}`}
                                                    onClick={() => {
                                                        setCopied(false);
                                                        p.onDismissCreated();
                                                    }}
                                                >
                                                    I&rsquo;ve saved it
                                                </button>
                                            </div>
                                        </div>
                                    )}
                                </div>

                                {creating && (
                                    <form
                                        className={styles.form}
                                        onSubmit={submit}
                                        noValidate
                                    >
                                        <label htmlFor="k-name">
                                            Name
                                            <input
                                                type="text"
                                                id="k-name"
                                                placeholder="e.g. analysis notebook"
                                                maxLength={80}
                                                autoComplete="off"
                                                value={name}
                                                onChange={(e) =>
                                                    setName(e.target.value)
                                                }
                                                autoFocus
                                            />
                                        </label>
                                        <div className={styles.lab}>
                                            <label htmlFor="k-days">
                                                Expires in (days)
                                            </label>
                                            <span className={styles.exp}>
                                                <input
                                                    type="number"
                                                    id="k-days"
                                                    min={1}
                                                    value={days}
                                                    disabled={never}
                                                    onChange={(e) =>
                                                        setDays(
                                                            Number(
                                                                e.target.value
                                                            )
                                                        )
                                                    }
                                                />
                                                <span className={styles.chk}>
                                                    <input
                                                        type="checkbox"
                                                        id="k-never"
                                                        checked={never}
                                                        onChange={(e) =>
                                                            setNever(
                                                                e.target.checked
                                                            )
                                                        }
                                                    />
                                                    <label htmlFor="k-never">
                                                        Never expires
                                                    </label>
                                                </span>
                                            </span>
                                        </div>
                                        <div className={styles.acts}>
                                            <button
                                                type="submit"
                                                className={`${styles.pill} ${styles.sm} ${styles.solid}`}
                                                disabled={!name.trim() || busy}
                                            >
                                                {busy ? 'Creating…' : 'Create'}
                                            </button>
                                            <button
                                                type="button"
                                                className={`${styles.pill} ${styles.sm}`}
                                                onClick={() => {
                                                    setCreating(false);
                                                    setName('');
                                                }}
                                            >
                                                Cancel
                                            </button>
                                        </div>
                                    </form>
                                )}

                                <ul className={styles.keyList}>
                                    {p.loadingKeys && p.keys.length === 0 ? (
                                        <li className={styles.msg}>
                                            Loading keys…
                                        </li>
                                    ) : p.keys.length === 0 ? (
                                        <li className={styles.msg}>
                                            No keys yet.
                                        </li>
                                    ) : (
                                        p.keys.map((k) => {
                                            const expired =
                                                !!k.expires_at &&
                                                new Date(k.expires_at) <
                                                    new Date();
                                            const state = k.revoked_at
                                                ? 'revoked'
                                                : expired
                                                  ? 'expired'
                                                  : 'active';
                                            return (
                                                <li
                                                    key={k.id}
                                                    className={`${styles.key}${state !== 'active' ? ` ${styles.off}` : ''}`}
                                                >
                                                    <div
                                                        className={
                                                            styles.keyMain
                                                        }
                                                    >
                                                        <span
                                                            className={
                                                                styles.kName
                                                            }
                                                        >
                                                            {k.name}
                                                            <span
                                                                className={`${styles.state}${state === 'active' ? ` ${styles.stateOn}` : ''}`}
                                                            >
                                                                {state}
                                                            </span>
                                                        </span>
                                                        <span
                                                            className={
                                                                styles.kMeta
                                                            }
                                                        >
                                                            <code>
                                                                {k.prefix}…
                                                            </code>{' '}
                                                            · last used{' '}
                                                            {day(
                                                                k.last_used_at
                                                            ) || 'never'}{' '}
                                                            ·{' '}
                                                            {k.expires_at
                                                                ? `expires ${day(k.expires_at)}`
                                                                : 'never expires'}
                                                        </span>
                                                    </div>
                                                    {state === 'active' &&
                                                    confirmId !== k.id ? (
                                                        <button
                                                            type="button"
                                                            className={`${styles.pill} ${styles.sm}`}
                                                            onClick={() =>
                                                                setConfirmId(
                                                                    k.id
                                                                )
                                                            }
                                                        >
                                                            Revoke
                                                        </button>
                                                    ) : (
                                                        <span />
                                                    )}
                                                    {confirmId === k.id && (
                                                        <div
                                                            className={`${styles.confirm} ${styles.keyConfirm}`}
                                                            role="group"
                                                            aria-label="Confirm revoke"
                                                        >
                                                            <p>
                                                                Revoke &ldquo;
                                                                {k.name}&rdquo;?
                                                                Anything using
                                                                it stops
                                                                working.
                                                            </p>
                                                            <div
                                                                className={
                                                                    styles.acts
                                                                }
                                                            >
                                                                <button
                                                                    type="button"
                                                                    className={`${styles.pill} ${styles.sm} ${styles.solid}`}
                                                                    onClick={async () => {
                                                                        await p.onRevoke(
                                                                            k.id
                                                                        );
                                                                        setConfirmId(
                                                                            null
                                                                        );
                                                                    }}
                                                                >
                                                                    Revoke key
                                                                </button>
                                                                <button
                                                                    type="button"
                                                                    className={`${styles.pill} ${styles.sm}`}
                                                                    onClick={() =>
                                                                        setConfirmId(
                                                                            null
                                                                        )
                                                                    }
                                                                >
                                                                    Cancel
                                                                </button>
                                                            </div>
                                                        </div>
                                                    )}
                                                </li>
                                            );
                                        })
                                    )}
                                </ul>
                            </section>
                        </div>
                        <div className={styles.rowPlain}>
                            <p>
                                <b>AI settings</b> · the models that build your
                                next mirror
                            </p>
                            <button
                                type="button"
                                className={`${styles.pill} ${styles.sm}`}
                                onClick={p.onSettings}
                            >
                                Open
                            </button>
                        </div>
                        <p className={styles.small}>
                            Each key gives full access to your account. Send it
                            as <code>Authorization: Bearer lk_live_…</code>.{' '}
                            <a href="/docs/spec-api-keys">API key spec</a>
                        </p>
                    </main>
                </div>
            </div>
            {p.children}
        </div>
    );
}

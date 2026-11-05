'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import type Dataset from '@/types/Dataset';
import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';
import { stripBrandPrefix } from '@/lib/brand/mirror/format';
import { DATASET_NAME_MAX_LENGTH } from '@/components/HomeApp/DatasetTileName';
import Atmosphere from './Atmosphere';
import { drawTilePreview } from './landingCanvas';
import styles from './Home.module.css';

/**
 * Algorithmic Mirror home (ADR-074), after mirror-design/mirror-home.html.
 * Presentation only: HomeApp owns the list, polling and every request and
 * hands its handlers in, so the platform and filescape homes are untouched.
 *
 * Each mirror is a glass tile: a sample-map preview, the name with an
 * inline rename, the video count, and Open / Delete with the confirm inside
 * the tile. A mirror still building shows its stage; a failed one says so.
 * The page foot carries the privacy line and "Delete all my data".
 */

export interface MirrorProgress {
    step: number;
    total_steps: number;
    progress: number;
    message: string;
}

export interface MirrorHomeProps {
    datasets: Dataset[];
    isLoading: boolean;
    backendReady: boolean;
    backendCheckStatus: string;
    busyStatus: string | null;
    error: string | null;
    onDismissError: () => void;
    userLoggedIn: boolean;
    isTenantUser: boolean;
    tenantSlug?: string | null;
    isOwner: (d: Dataset) => boolean;
    progress: Record<number, MirrorProgress>;
    onOpen: (d: Dataset) => void;
    onNew: () => void;
    onSignIn: () => void;
    onSignOut: () => void;
    onGuide: () => void;
    onAbout: () => void;
    onSettings?: () => void;
    onRename: (d: Dataset, next: string) => Promise<void>;
    onDelete: (d: Dataset) => Promise<void>;
    onDeleteAll: (targets: Dataset[]) => Promise<void>;
    /** Modals rendered by HomeApp (guide, about, login, settings). */
    children?: ReactNode;
}

const BUSY = new Set(['processing', 'pending', 'updating']);
const FAILED = new Set(['error', 'failed']);

const displayName = (d: Dataset) => stripBrandPrefix(d.name, 'Algorithmic Mirror');

function builtOn(iso: string): string {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString('en-US', { day: 'numeric', month: 'short', year: 'numeric' });
}

function Preview({ d, grow }: { d: Dataset; grow: number | null }) {
    const ref = useRef<HTMLCanvasElement>(null);
    useEffect(() => {
        const cv = ref.current;
        if (!cv || !cv.getContext?.('2d')) return;
        const draw = () => drawTilePreview(cv, d.id, grow);
        draw();
        const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
        ro?.observe(cv);
        return () => ro?.disconnect();
    }, [d.id, grow]);
    return <canvas ref={ref} aria-hidden />;
}

const Pencil = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden>
        <path d="M9.5 2.5 L11.5 4.5 L5 11 L2.5 11.5 L3 9 Z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
    </svg>
);
const Ok = () => (
    <svg width="14" height="14" viewBox="0 0 12 12" aria-hidden>
        <path d="M2 6.4 L4.8 9 L10 3" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
);
const Cross = () => (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden>
        <path d="M2.5 2.5 L9.5 9.5 M9.5 2.5 L2.5 9.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
);
const Lock = ({ open }: { open?: boolean }) => (
    <svg width="11" height="12" viewBox="0 0 11 12" aria-hidden>
        <rect x="1" y="5" width="9" height="6.2" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
        <path d={open ? 'M3 5 V3.5 a2.5 2.5 0 0 1 5 0' : 'M3 5 V3.5 a2.5 2.5 0 0 1 5 0 V5'} fill="none" stroke="currentColor" strokeWidth="1.2" />
    </svg>
);
const Shield = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden>
        <path d="M7 1 L12 3 V7 C12 10 9.5 12.5 7 13 C4.5 12.5 2 10 2 7 V3 Z" fill="none" stroke="var(--am-ink-dim)" strokeWidth="1.2" />
    </svg>
);

function NameRow({ d, canEdit, onRename }: { d: Dataset; canEdit: boolean; onRename: (next: string) => Promise<void> }) {
    const name = displayName(d);
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState(name);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const input = useRef<HTMLInputElement>(null);

    useEffect(() => {
        if (editing) {
            input.current?.focus();
            input.current?.select();
        }
    }, [editing]);

    const commit = async () => {
        if (saving) return;
        const next = draft.split(/\s+/).filter(Boolean).join(' ');
        if (!next) return setError("Name can't be empty.");
        if (next.length > DATASET_NAME_MAX_LENGTH) return setError(`Name must be at most ${DATASET_NAME_MAX_LENGTH} characters.`);
        if (next === name) return setEditing(false);
        setSaving(true);
        setError(null);
        try {
            await onRename(next);
            setEditing(false);
        } catch (err) {
            setError(err instanceof Error && err.message ? err.message : 'Could not rename the mirror.');
        } finally {
            setSaving(false);
        }
    };

    if (!editing) {
        return (
            <div className={styles.name}>
                <h2>{name}</h2>
                {canEdit && (
                    <button
                        type="button"
                        className={styles.ico}
                        aria-label={`Rename ${name}`}
                        onClick={() => {
                            setDraft(name);
                            setError(null);
                            setEditing(true);
                        }}
                    >
                        <Pencil />
                    </button>
                )}
            </div>
        );
    }
    return (
        <form
            className={styles.rename}
            noValidate
            onSubmit={(e) => {
                e.preventDefault();
                commit();
            }}
        >
            <input
                ref={input}
                value={draft}
                maxLength={DATASET_NAME_MAX_LENGTH}
                disabled={saving}
                aria-label="Mirror name"
                aria-invalid={error ? true : undefined}
                onChange={(e) => {
                    setDraft(e.target.value);
                    if (error) setError(null);
                }}
                onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                        e.preventDefault();
                        setEditing(false);
                    }
                }}
            />
            <button className={styles.ico} type="submit" aria-label="Save name" disabled={saving}>
                <Ok />
            </button>
            <button className={styles.ico} type="button" aria-label="Cancel renaming" onClick={() => setEditing(false)}>
                <Cross />
            </button>
            {error && (
                <span className={styles.err} role="alert">
                    {error}
                </span>
            )}
        </form>
    );
}

function MirrorTile({
    d,
    owner,
    ready,
    progress,
    onOpen,
    onRename,
    onDelete,
}: {
    d: Dataset;
    owner: boolean;
    ready: boolean;
    progress?: MirrorProgress;
    onOpen: () => void;
    onRename: (next: string) => Promise<void>;
    onDelete: () => Promise<void>;
}) {
    const [confirming, setConfirming] = useState(false);
    const [deleting, setDeleting] = useState(false);
    const busy = BUSY.has(d.status) && d.status !== 'updating';
    const failed = FAILED.has(d.status);
    const tearingDown = d.status === 'deleting' || deleting;
    const openable = !busy && !failed && !tearingDown && ready;
    const name = displayName(d);
    const total = progress?.total_steps || 5;
    const step = Math.max(1, Math.min(total, progress?.step || 1));
    const pct = Math.max(0, Math.min(100, progress?.progress ?? 0));
    const grow = failed ? null : busy ? Math.max(0.05, pct / 100) : 1;

    const del = async () => {
        setDeleting(true);
        try {
            await onDelete();
        } finally {
            setDeleting(false);
            setConfirming(false);
        }
    };

    const delPill = owner ? (
        <button type="button" className={`${styles.pill} ${styles.sm}`} onClick={() => setConfirming(true)} disabled={!ready}>
            Delete
        </button>
    ) : null;

    let body: ReactNode;
    if (confirming && !tearingDown) {
        body = (
            <div className={styles.confirm} role="group" aria-labelledby={`cf-${d.id}`}>
                <h3 id={`cf-${d.id}`}>Delete &ldquo;{name}&rdquo;?</h3>
                <p>
                    {busy
                        ? 'This stops building it and removes the files it was made from.'
                        : "This removes the mirror and the files it was built from. You can't undo it."}
                </p>
                <div className={styles.acts}>
                    <button type="button" className={`${styles.pill} ${styles.sm} ${styles.solid}`} onClick={del}>
                        Delete mirror
                    </button>
                    <button type="button" className={`${styles.pill} ${styles.sm}`} onClick={() => setConfirming(false)}>
                        Cancel
                    </button>
                </div>
            </div>
        );
    } else if (tearingDown) {
        body = (
            <div className={styles.footM}>
                <span className={styles.cap} role="status">
                    Deleting…
                </span>
                {d.status === 'deleting' && !deleting && owner && (
                    // A delete that died half-way can be retried.
                    <span className={styles.acts}>
                        <button type="button" className={`${styles.pill} ${styles.sm}`} onClick={() => setConfirming(true)}>
                            Retry delete
                        </button>
                    </span>
                )}
            </div>
        );
    } else if (busy) {
        body = (
            <>
                <div className={styles.building}>
                    <div className={styles.row1}>
                        <span className={styles.big}>
                            {step}
                            <span>/{total}</span>
                        </span>
                        <span className={styles.now}>{progress?.message || 'Waiting to start'}</span>
                    </div>
                    <div className={styles.segs} aria-hidden>
                        {Array.from({ length: total }, (_, i) => {
                            const within = Math.max(0, Math.min(1, (pct / 100) * total - i));
                            const cls = i < step - 1 ? styles.on : i === step - 1 ? styles.cur : '';
                            return <i key={i} className={cls} style={i === step - 1 ? { ['--p' as string]: `${Math.round(within * 100)}%` } : undefined} />;
                        })}
                    </div>
                </div>
                <div className={styles.footM}>
                    <span className={styles.cap}>Building</span>
                    <span className={styles.acts}>{delPill}</span>
                </div>
            </>
        );
    } else if (failed) {
        body = (
            <>
                <p className={styles.msg}>
                    This mirror couldn&rsquo;t be built. Delete it and try again, or write to{' '}
                    <span className={styles.sel}>viral-grads@media.mit.edu</span>.
                </p>
                <div className={styles.footM}>
                    <span className={styles.cap}>Failed</span>
                    <span className={styles.acts}>{delPill}</span>
                </div>
            </>
        );
    } else {
        body = (
            <>
                <div className={styles.nums}>
                    <div>
                        <b>{(d.num_objects ?? 0).toLocaleString('en-US')}</b>
                        <span className={styles.cap}>videos</span>
                    </div>
                </div>
                <div className={styles.footM}>
                    <span className={styles.cap}>
                        <Lock open={d.public} />
                        {d.public ? 'Public' : 'Private'}
                        {d.created_at ? ` · ${builtOn(d.created_at)}` : ''}
                        {d.status === 'updating' ? ' · syncing' : ''}
                    </span>
                    <span className={styles.acts}>
                        <button type="button" className={`${styles.pill} ${styles.sm} ${styles.solid}`} onClick={onOpen} disabled={!openable}>
                            Open
                        </button>
                        {delPill}
                    </span>
                </div>
            </>
        );
    }

    return (
        <article className={`${styles.glass} ${styles.m}${confirming || tearingDown ? ` ${styles.dim}` : ''}`} aria-label={name}>
            <button
                type="button"
                className={styles.pv}
                aria-label={`Open ${name}`}
                tabIndex={openable ? 0 : -1}
                disabled={!openable}
                onClick={onOpen}
            >
                <Preview d={d} grow={grow} />
            </button>
            <NameRow d={d} canEdit={owner && !busy && !failed && !tearingDown} onRename={onRename} />
            {body}
        </article>
    );
}

export default function MirrorHome(p: MirrorHomeProps) {
    const [wipeOpen, setWipeOpen] = useState(false);
    const [wiping, setWiping] = useState(false);
    const owned = p.datasets.filter(p.isOwner);
    const ready = p.backendReady && !p.busyStatus;

    return (
        <div className={styles.screen}>
            <Atmosphere />
            <div className={styles.page}>
                <header className={styles.top}>
                    <div className={styles.crumb}>
                        <Link href="/" className={styles.brand}>
                            Algorithmic Mirror
                        </Link>
                        {p.isTenantUser && p.tenantSlug && (
                            <>
                                <span className={styles.sep}>/</span>
                                <span className={styles.cap}>{p.tenantSlug}</span>
                            </>
                        )}
                    </div>
                    <nav className={styles.links} aria-label="Site">
                        <button type="button" className={styles.opt} onClick={p.onGuide} disabled={!p.backendReady}>
                            Guide
                        </button>
                        {!p.isTenantUser && (
                            <button type="button" className={styles.opt} onClick={p.onAbout} disabled={!p.backendReady}>
                                About
                            </button>
                        )}
                        {!p.isTenantUser && p.onSettings && (
                            <button type="button" className={styles.opt} onClick={p.onSettings} disabled={!p.backendReady}>
                                AI settings
                            </button>
                        )}
                        {!p.isTenantUser &&
                            (p.userLoggedIn ? (
                                <>
                                    <button type="button" onClick={p.onSignOut} disabled={!p.backendReady}>
                                        Sign out
                                    </button>
                                    <Link href="/account" className={`${styles.pill} ${styles.navPill}`}>
                                        Account
                                    </Link>
                                </>
                            ) : (
                                <button type="button" className={`${styles.pill} ${styles.navPill}`} onClick={p.onSignIn} disabled={!p.backendReady}>
                                    Sign in
                                </button>
                            ))}
                    </nav>
                </header>

                <div className={styles.body}>
                    <main className={styles.stage}>
                        <div className={styles.titleRow}>
                            <div className={styles.lead}>
                                <h1 id="h-home">{p.userLoggedIn ? 'Your mirrors' : 'Mirrors'}</h1>
                            </div>
                            {!p.isTenantUser && p.datasets.length > 0 && (
                                <button type="button" className={`${styles.pill} ${styles.solid}`} onClick={p.onNew} disabled={!p.backendReady}>
                                    New mirror +
                                </button>
                            )}
                        </div>

                        {p.isLoading && p.datasets.length === 0 ? (
                            <p className={styles.loading} role="status">
                                Loading mirrors…
                            </p>
                        ) : p.datasets.length === 0 ? (
                            <section className={styles.mirrors} aria-labelledby="h-home">
                                <div className={`${styles.glass} ${styles.empty}`}>
                                    <div className={styles.pv} aria-hidden>
                                        <EmptyPreview />
                                    </div>
                                    <div className={styles.txt}>
                                        <h2>No mirrors yet</h2>
                                        <p>Add your YouTube, TikTok or Netflix history to see the first one.</p>
                                        {!p.isTenantUser && (
                                            <button type="button" className={`${styles.pill} ${styles.solid}`} onClick={p.onNew} disabled={!p.backendReady}>
                                                New mirror +
                                            </button>
                                        )}
                                    </div>
                                </div>
                            </section>
                        ) : (
                            <section className={`${styles.mirrors} ${styles.two}`} aria-labelledby="h-home">
                                {p.datasets.map((d) => (
                                    <MirrorTile
                                        key={d.slug}
                                        d={d}
                                        owner={p.userLoggedIn && p.isOwner(d)}
                                        ready={ready}
                                        progress={p.progress[d.id]}
                                        onOpen={() => p.onOpen(d)}
                                        onRename={(next) => p.onRename(d, next)}
                                        onDelete={() => p.onDelete(d)}
                                    />
                                ))}
                            </section>
                        )}
                    </main>

                    {wipeOpen ? (
                        <section className={`${styles.glass} ${styles.wipe}`} aria-labelledby="h-wipe" role="group">
                            <div>
                                <h3 id="h-wipe">Delete everything?</h3>
                                <p>
                                    Your {owned.length === 1 ? 'mirror' : `${owned.length} mirrors`} and the files{' '}
                                    {owned.length === 1 ? 'it was' : 'they were'} built from. You can&rsquo;t undo it.
                                </p>
                            </div>
                            <div className={styles.acts}>
                                <button
                                    type="button"
                                    className={`${styles.pill} ${styles.solid}`}
                                    disabled={wiping || !ready}
                                    onClick={async () => {
                                        setWiping(true);
                                        try {
                                            await p.onDeleteAll(owned);
                                        } finally {
                                            setWiping(false);
                                            setWipeOpen(false);
                                        }
                                    }}
                                >
                                    {wiping ? 'Deleting…' : 'Delete everything'}
                                </button>
                                <button type="button" className={styles.pill} onClick={() => setWipeOpen(false)} disabled={wiping}>
                                    Cancel
                                </button>
                            </div>
                        </section>
                    ) : (
                        <footer className={styles.foot}>
                            <div className={styles.privacy}>
                                <Shield />
                                <p>
                                    Your files build your mirror and nothing else. Delete them, and the mirror, at any time.
                                    <small>{PLATFORM_DISCLAIMER}</small>
                                </p>
                            </div>
                            {p.userLoggedIn && owned.length > 0 && (
                                <button type="button" className={styles.pill} onClick={() => setWipeOpen(true)} disabled={!ready}>
                                    Delete all my data
                                </button>
                            )}
                        </footer>
                    )}
                </div>
            </div>

            {(!p.backendReady || p.busyStatus) && (
                <div className={styles.overlay} role="status">
                    <span className={styles.spinner} aria-hidden />
                    <span>{p.busyStatus || p.backendCheckStatus}</span>
                </div>
            )}
            {p.error && (
                <div className={styles.overlay} role="alert">
                    <span>{p.error}</span>
                    <button type="button" className={`${styles.pill} ${styles.sm}`} onClick={p.onDismissError}>
                        OK
                    </button>
                </div>
            )}
            {p.children}
        </div>
    );
}

function EmptyPreview() {
    const ref = useRef<HTMLCanvasElement>(null);
    useEffect(() => {
        const cv = ref.current;
        if (!cv || !cv.getContext?.('2d')) return;
        const draw = () => drawTilePreview(cv, 0, null);
        draw();
        const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
        ro?.observe(cv);
        return () => ro?.disconnect();
    }, []);
    return <canvas ref={ref} aria-hidden />;
}

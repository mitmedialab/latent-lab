'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';

import { BASE_URL } from '@/constants';
import Dataset from '@/types/Dataset';
import {
    DROPWELL_SEEDS,
    TERRAIN_INK,
    buildTerrainPaths,
    terrainStroke,
} from '@/lib/brand/terrain';
import styles from './NewLandscape.module.css';

/**
 * Filescape "New Landscape" (ADR-074) — the first-run sheet from the
 * filescape design handoff, over the v2 `folder` live-source door.
 *
 * Everything here is real: the folder picker is NSOpenPanel via IPC, a
 * dropped folder resolves through webUtils.getPathForFile, creation posts
 * to /create-live-url-dataset with source_type=folder and engine=v2, the
 * processing state is the existing /upload-progress page, "Recent
 * landscapes" are the user's live-folder datasets, and the embedding step
 * names the provider actually configured rather than asserting on-device.
 */

interface EffectiveSettings {
    embedding_provider?: string;
    embedding_model?: string;
}

const MINI_W = 230;
const MINI_H = 110;
const TONES = ['moss', 'teal', 'amber', 'ocean', 'sand', 'clay'] as const;

function baseName(p: string): string {
    const parts = p.replace(/[\\/]+$/, '').split(/[\\/]/);
    return parts[parts.length - 1] || p;
}

function relativeTime(iso: string | undefined): string {
    if (!iso) return '';
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return '';
    const s = Math.max(0, (Date.now() - then) / 1000);
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.round(s / 60)}m ago`;
    if (s < 86400) return `${Math.round(s / 3600)}h ago`;
    if (s < 86400 * 2) return 'Yesterday';
    return `${Math.round(s / 86400)}d ago`;
}

function tildePath(p: string | null | undefined, home: string | null): string {
    if (!p) return '';
    return home && p.startsWith(home) ? `~${p.slice(home.length)}` : p;
}

/** Decorative terrain miniature for the dropwell (handoff: 230×110 field). */
function TerrainMiniature() {
    const contours = useMemo(() => buildTerrainPaths(DROPWELL_SEEDS, MINI_W, MINI_H, { step: 5 }), []);
    return (
        <svg
            className={styles.miniature}
            viewBox={`0 0 ${MINI_W} ${MINI_H}`}
            width={MINI_W}
            height={MINI_H}
            aria-hidden
        >
            {contours.map((c, i) => {
                const { opacity, width } = terrainStroke(c.level);
                return (
                    <path
                        key={i}
                        d={c.d}
                        fill="none"
                        stroke={TERRAIN_INK}
                        strokeWidth={width}
                        strokeOpacity={Math.min(1, opacity + 0.12)}
                    />
                );
            })}
        </svg>
    );
}

export default function NewLandscape() {
    const router = useRouter();
    const [dragOver, setDragOver] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [recent, setRecent] = useState<Dataset[]>([]);
    const [ai, setAi] = useState<EffectiveSettings | null>(null);

    const api = typeof window !== 'undefined' ? window.electronAPI : undefined;
    const canChoose = typeof api?.chooseFolder === 'function';

    // Recent landscapes = the user's live-folder datasets, newest first.
    useEffect(() => {
        let cancelled = false;
        (async () => {
            try {
                const r = await fetch(`${BASE_URL}/dataset`, { credentials: 'include' });
                if (!r.ok) return;
                const rows = (await r.json()) as Dataset[];
                if (cancelled || !Array.isArray(rows)) return;
                setRecent(
                    rows
                        .filter((d) => d.data_type === 'live_folder')
                        .sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''))
                        .slice(0, 4),
                );
            } catch {
                /* best-effort */
            }
        })();
        return () => {
            cancelled = true;
        };
    }, []);

    // Which embedder is really in use — the copy is derived, not asserted.
    useEffect(() => {
        let cancelled = false;
        (async () => {
            try {
                const r = await fetch(`${BASE_URL}/v1/auth/me/settings`, { credentials: 'include' });
                if (!r.ok) return;
                const payload = await r.json();
                if (!cancelled) setAi(payload?.effective_settings || {});
            } catch {
                /* best-effort */
            }
        })();
        return () => {
            cancelled = true;
        };
    }, []);

    const onDevice = ai?.embedding_provider === 'ollama';
    const embedLine = ai
        ? onDevice
            ? `${ai.embedding_model || 'a local model'} on your Mac`
            : `${ai.embedding_model || 'the configured model'} via ${ai.embedding_provider || 'your provider'}`
        : 'the configured model';

    const createLandscape = useCallback(
        async (folderPath: string) => {
            setBusy(true);
            setError(null);
            try {
                const response = await fetch(`${BASE_URL}/create-live-url-dataset`, {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        name: baseName(folderPath),
                        description: '',
                        source_type: 'folder',
                        source_url: folderPath,
                        public: false,
                        settings: { engine: 'v2' },
                    }),
                });
                if (!response.ok) {
                    const data = await response.json().catch(() => null);
                    const detail = data?.detail;
                    throw new Error(
                        typeof detail === 'string'
                            ? detail
                            : Array.isArray(detail)
                              ? detail.map((e: { msg?: string }) => e.msg || String(e)).join('; ')
                              : 'Could not create the landscape.',
                    );
                }
                const data = (await response.json()) as { slug: string };
                router.push(`/upload-progress?slug=${encodeURIComponent(data.slug)}`);
            } catch (e) {
                setError(e instanceof Error ? e.message : 'Could not create the landscape.');
                setBusy(false);
            }
        },
        [router],
    );

    const chooseFolder = useCallback(async () => {
        if (!api?.chooseFolder) return;
        const picked = await api.chooseFolder();
        if (picked) await createLandscape(picked);
    }, [api, createLandscape]);

    const onDrop = useCallback(
        async (e: React.DragEvent) => {
            e.preventDefault();
            setDragOver(false);
            const file = e.dataTransfer.files?.[0];
            if (!file) return;
            const p = api?.pathForFile?.(file) ?? null;
            if (!p) {
                setError('Drop a folder from Finder, or use Choose Folder.');
                return;
            }
            await createLandscape(p);
        },
        [api, createLandscape],
    );

    const home = useMemo(() => {
        const first = recent.find((d) => d.folder_path);
        const m = first?.folder_path?.match(/^(\/Users\/[^/]+)/);
        return m ? m[1] : null;
    }, [recent]);

    return (
        <main className={styles.sheet}>
            <div className="fs-wash" />
            <section className={styles.column}>
                <header className={styles.head}>
                    {/* App icon (the committed handoff mark) */}
                    <img className={styles.appIcon} src="/brand/filescape/glyph.svg" alt="" width={52} height={52} />
                    <h1 className={styles.title}>Create a new landscape</h1>
                    <p className={styles.sub}>
                        Point filescape at a folder. Files stay where they are — only a small
                        index is stored on your Mac.
                    </p>
                </header>

                {error && <div className={styles.error}>{error}</div>}

                <div
                    className={`fs-glass ${styles.dropwell} ${dragOver ? styles.dropwellActive : ''}`}
                    onDragOver={(e) => {
                        e.preventDefault();
                        setDragOver(true);
                    }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={onDrop}
                >
                    <div className={styles.dropGuide}>
                        <TerrainMiniature />
                        <div className={styles.dropTitle}>Drop a folder here</div>
                        <div className={styles.dropOr}>or</div>
                        <button
                            type="button"
                            className={`fs-btn-accent ${styles.chooseButton}`}
                            onClick={chooseFolder}
                            disabled={busy || !canChoose}
                        >
                            {busy ? 'Creating…' : 'Choose Folder…'}
                        </button>
                        <div className={styles.formats}>PDF · DOCX · Markdown · Images · Code</div>
                    </div>
                </div>

                <ol className={styles.steps}>
                    <li>
                        <span className={styles.stepN}>1.</span>
                        <span className={styles.stepTitle}>Reads locally</span>
                        <span className={styles.stepSub}>text &amp; images</span>
                    </li>
                    <li>
                        <span className={styles.stepN}>2.</span>
                        <span className={styles.stepTitle}>Embeds</span>
                        <span className={styles.stepSub}>{embedLine}</span>
                    </li>
                    <li>
                        <span className={styles.stepN}>3.</span>
                        <span className={styles.stepTitle}>Contours by density</span>
                        <span className={styles.stepSub}>UMAP · labeled clusters</span>
                    </li>
                </ol>

                <p className={styles.privacy}>
                    <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden>
                        <path
                            d="M7 10V8a5 5 0 0 1 10 0v2h1a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1h1Zm2 0h6V8a3 3 0 1 0-6 0v2Z"
                            fill="currentColor"
                        />
                    </svg>
                    {ai === null
                        ? 'Files stay on your Mac.'
                        : onDevice
                          ? 'Files and embeddings stay on your Mac.'
                          : `Files stay on your Mac; embeddings are computed by ${ai.embedding_provider}.`}
                </p>

                {recent.length > 0 && (
                    <div className={`fs-glass fs-glass--flush ${styles.recent}`}>
                        <div className="fs-micro">Recent landscapes</div>
                        <ul className={styles.recentList}>
                            {recent.map((d, i) => (
                                <li key={d.id}>
                                    <button
                                        type="button"
                                        className={styles.recentRow}
                                        onClick={() => router.push(`/${d.slug}`)}
                                    >
                                        <span
                                            className={styles.toneDot}
                                            style={{ background: `var(--fs-tone-${TONES[i % TONES.length]})` }}
                                        />
                                        <span className={styles.recentMain}>
                                            <span className={`fs-mono ${styles.recentPath}`}>
                                                {tildePath(d.folder_path, home) || d.name}
                                            </span>
                                            <span className={styles.recentSub}>
                                                {typeof d.num_objects === 'number'
                                                    ? `${d.num_objects.toLocaleString()} files`
                                                    : d.name}
                                                {d.status && d.status !== 'complete' ? ` · ${d.status}` : ''}
                                            </span>
                                        </span>
                                        <span className={styles.recentTime}>{relativeTime(d.created_at)}</span>
                                        <span className={styles.chevron}>›</span>
                                    </button>
                                </li>
                            ))}
                        </ul>
                    </div>
                )}

                <div className={styles.dots} aria-hidden>
                    <span className={styles.dotActive} />
                    <span className={styles.dot} />
                    <span className={styles.dot} />
                </div>
            </section>
        </main>
    );
}

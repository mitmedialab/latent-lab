'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';

import {
    PLATFORMS,
    PLATFORM_DISCLAIMER,
    PLATFORM_KEYS,
    type PlatformKey,
} from '@/lib/brand/mirror/cloud';
import styles from './Upload.module.css';

/**
 * Algorithmic Mirror — upload (ADR-074), after mirror-design/mirror-upload.html,
 * over the existing social-media door. The handlers are the same
 * `useDatasetUpload` ones the platform's tab uses: a file per platform, then
 * one POST to /merge_social_media_files_to_sparse_csv and on to
 * /upload-progress.
 *
 * The three platform rows are the drop zone: dropped files sort themselves
 * by name, and a file the name cannot place falls back to the row it was
 * dropped on. Accepted formats are exactly what the server parses; .zip is
 * not.
 */

interface MirrorUploadProps {
    onSocialMediaFileDrop: (platform: PlatformKey) => (files: File[]) => void;
    onProceed: () => void;
    isLoading?: boolean;
    /** Bytes of the POST sent so far; null when nothing is in flight. */
    progress?: { loaded: number; total: number } | null;
    /** Set once the server accepted the files: the new mirror's slug. */
    uploadedSlug?: string | null;
    /** The signed-in account's email, named in the confirmation. */
    email?: string | null;
    /** The deployment can send mail, so the confirmation may promise one. */
    emailNotifications?: boolean;
}

// What the server's parsers accept, per platform (main.py parse_* functions).
const ACCEPT: Record<
    PlatformKey,
    { exts: string[]; expected: string; alt: string }
> = {
    youtube: {
        exts: ['.json', '.html'],
        expected: 'watch-history.json',
        alt: '.html',
    },
    tiktok: {
        exts: ['.json', '.txt'],
        expected: 'user_data.json',
        alt: 'Watch History.txt',
    },
    netflix: {
        exts: ['.csv', '.numbers'],
        expected: 'ViewingActivity.csv',
        alt: '.numbers',
    },
};

const COLOR: Record<PlatformKey, string> = {
    youtube: 'var(--am-youtube)',
    tiktok: 'var(--am-tiktok)',
    netflix: 'var(--am-netflix)',
};

/** Route a dropped file to a platform by its name/extension; null if unclear. */
export function detectPlatform(file: File): PlatformKey | null {
    const name = file.name.toLowerCase();
    const ext = name.slice(name.lastIndexOf('.'));
    if (ext === '.html') return 'youtube';
    if (ext === '.txt') return 'tiktok';
    if (ext === '.csv' || ext === '.numbers') return 'netflix';
    if (ext === '.json') {
        if (name.includes('watch-history') || name.includes('youtube'))
            return 'youtube';
        if (name.includes('user_data') || name.includes('tiktok'))
            return 'tiktok';
    }
    return null;
}

function formatBytes(n: number): string {
    if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function Check() {
    return (
        <svg width="18" height="18" viewBox="0 0 12 12" aria-hidden>
            <path
                d="M2 6.4 L4.8 9 L10 3"
                stroke="#000"
                strokeWidth="1.6"
                fill="none"
                strokeLinecap="round"
                strokeLinejoin="round"
            />
        </svg>
    );
}

/** Upload state as words and a 0–1 fill: sending bytes, then the server reading them. */
export function describeProgress(
    progress: { loaded: number; total: number } | null | undefined
): { label: string; detail: string; fraction: number | null } | null {
    if (!progress) return null;
    const { loaded, total } = progress;
    if (total > 0 && loaded >= total) {
        return {
            label: 'Reading your files',
            detail: 'This can take a minute for a long history.',
            fraction: null,
        };
    }
    const fraction = total > 0 ? loaded / total : 0;
    return {
        label: `Uploading · ${Math.floor(fraction * 100)}%`,
        detail:
            total > 0
                ? `${formatBytes(loaded)} of ${formatBytes(total)}`
                : 'Starting…',
        fraction,
    };
}

export default function MirrorUpload({
    onSocialMediaFileDrop,
    onProceed,
    isLoading,
    progress,
    uploadedSlug,
    email,
    emailNotifications,
}: MirrorUploadProps) {
    const [files, setFiles] = useState<Partial<Record<PlatformKey, File>>>({});
    const [just, setJust] = useState<PlatformKey | null>(null);
    const [dragging, setDragging] = useState(false);
    const [target, setTarget] = useState<PlatformKey | null>(null);
    const [notice, setNotice] = useState<string | null>(null);
    const [helpOpen, setHelpOpen] = useState(false);
    const inputs = useRef<
        Partial<Record<PlatformKey, HTMLInputElement | null>>
    >({});
    const helpBody = useRef<HTMLDListElement>(null);
    const depth = useRef(0);

    // On a short screen the steps open below the fold of the scrolling
    // middle, so the click would look like it did nothing: bring them in.
    useEffect(() => {
        if (!helpOpen) return;
        const reduce = window.matchMedia?.(
            '(prefers-reduced-motion: reduce)'
        ).matches;
        helpBody.current?.scrollIntoView?.({
            block: 'nearest',
            behavior: reduce ? 'auto' : 'smooth',
        });
    }, [helpOpen]);

    const attach = useCallback(
        (platform: PlatformKey, file: File) => {
            const ext = file.name
                .toLowerCase()
                .slice(file.name.lastIndexOf('.'));
            if (!ACCEPT[platform].exts.includes(ext)) {
                setNotice(
                    `${PLATFORMS[platform].name} exports are ${ACCEPT[platform].exts.join(' or ')} files.`
                );
                return;
            }
            setNotice(null);
            setFiles((prev) => ({ ...prev, [platform]: file }));
            setJust(platform);
            onSocialMediaFileDrop(platform)([file]);
        },
        [onSocialMediaFileDrop]
    );

    const clearDrag = () => {
        depth.current = 0;
        setDragging(false);
        setTarget(null);
    };

    const onDrop = useCallback(
        (e: React.DragEvent, slot: PlatformKey | null) => {
            e.preventDefault();
            e.stopPropagation();
            clearDrag();
            setNotice(null);
            const dropped = Array.from(e.dataTransfer.files || []);
            let unrouted = 0;
            for (const f of dropped) {
                const p = detectPlatform(f) ?? slot;
                if (p) attach(p, f);
                else unrouted++;
            }
            if (unrouted)
                setNotice(
                    "Couldn't tell which platform some files came from. Drop each one on its platform, or tap the platform to choose it."
                );
        },
        [attach]
    );

    const ready = PLATFORM_KEYS.filter((k) => files[k]).length;
    const status = describeProgress(isLoading ? progress : null);

    const header = (
        <header className={styles.top}>
            <div className={styles.crumb}>
                <Link href="/" className={styles.brand}>
                    Algorithmic Mirror
                </Link>
            </div>
        </header>
    );

    // The server has the files: the build runs on without this page, so
    // say so instead of jumping to the progress screen.
    if (uploadedSlug) {
        return (
            <main className={styles.screen}>
                <div className={styles.page}>
                    {header}
                    <div className={styles.body}>
                        <section
                            className={styles.done}
                            aria-labelledby="upload-done"
                        >
                            <div className={styles.lead}>
                                <h1 id="upload-done">
                                    Your mirror is on its way.
                                </h1>
                                <p>
                                    We have your files. Building the mirror
                                    takes a while, up to an hour for a long
                                    history.{' '}
                                    {emailNotifications ? (
                                        <>
                                            We&rsquo;ll email{' '}
                                            {email ? <b>{email}</b> : 'you'}{' '}
                                            when it&rsquo;s ready, so you can
                                            close this page.
                                        </>
                                    ) : (
                                        <>
                                            You can close this page; it will
                                            be waiting in Your mirrors.
                                        </>
                                    )}
                                </p>
                            </div>
                            <div className={styles.doneActs}>
                                <Link
                                    href="/app"
                                    className={`${styles.pill} ${styles.solid}`}
                                >
                                    Go to your mirrors{' '}
                                    <span aria-hidden>→</span>
                                </Link>
                                <Link
                                    href={`/upload-progress?slug=${encodeURIComponent(uploadedSlug)}`}
                                    className={styles.pill}
                                >
                                    Watch it being built
                                </Link>
                            </div>
                        </section>
                    </div>
                </div>
            </main>
        );
    }

    return (
        <main className={styles.screen}>
            <div className={styles.page}>
                {header}

                <div className={styles.body}>
                    <div className={styles.stage}>
                        <div className={styles.side}>
                            <div className={styles.lead}>
                                <h1>Add your watch history.</h1>
                                <p>
                                    Every platform is required to give you a
                                    copy of your own watch history. Request it,
                                    then drag the files here.
                                </p>
                            </div>

                            <div
                                className={`${styles.help} ${helpOpen ? styles.helpOpen : ''}`}
                            >
                                <div className={styles.helpHead}>
                                    <button
                                        type="button"
                                        className={styles.summary}
                                        aria-expanded={helpOpen}
                                        onClick={() => setHelpOpen((v) => !v)}
                                    >
                                        <b>How to request your export</b>
                                    </button>
                                    <span className={styles.cap}>
                                        youtube ≈ 2 days · tiktok ≈ 4 days ·
                                        netflix instant
                                    </span>
                                </div>
                                {helpOpen && (
                                    <dl ref={helpBody}>
                                        <dt>
                                            <i
                                                className={styles.dot}
                                                style={{
                                                    background: COLOR.youtube,
                                                }}
                                            />
                                            YouTube
                                        </dt>
                                        <dd>
                                            Google Takeout → select only YouTube
                                            and YouTube Music → history → choose
                                            JSON. You&rsquo;ll get{' '}
                                            <code>watch-history.json</code> (or
                                            the HTML version; both work).
                                        </dd>
                                        <dt>
                                            <i
                                                className={styles.dot}
                                                style={{
                                                    background: COLOR.tiktok,
                                                }}
                                            />
                                            TikTok
                                        </dt>
                                        <dd>
                                            Settings and privacy → Account →
                                            Download your data → JSON. The
                                            archive contains{' '}
                                            <code>user_data.json</code> (a TXT
                                            export also works).
                                        </dd>
                                        <dt>
                                            <i
                                                className={styles.dot}
                                                style={{
                                                    background: COLOR.netflix,
                                                }}
                                            />
                                            Netflix
                                        </dt>
                                        <dd>
                                            Account → Profile → Viewing activity
                                            → Download all. You&rsquo;ll get{' '}
                                            <code>ViewingActivity.csv</code>{' '}
                                            immediately.
                                        </dd>
                                    </dl>
                                )}
                            </div>
                            <p className={styles.fine}>{PLATFORM_DISCLAIMER}</p>
                        </div>

                        <section
                            className={styles.work}
                            aria-label="Your export files"
                        >
                            <div
                                className={`${styles.slots} ${dragging ? styles.dragging : ''}${isLoading ? ` ${styles.locked}` : ''}`}
                                onDragEnter={(e) => {
                                    e.preventDefault();
                                    depth.current++;
                                    setDragging(true);
                                }}
                                onDragLeave={() => {
                                    if (--depth.current <= 0) clearDrag();
                                }}
                                onDragOver={(e) => e.preventDefault()}
                                onDrop={(e) => onDrop(e, null)}
                            >
                                <div className={styles.slotsHead}>
                                    <b>Drag all your files here at once</b>
                                </div>
                                {status && (
                                    <div
                                        className={styles.progress}
                                        role="status"
                                        aria-live="polite"
                                    >
                                        <div className={styles.progressText}>
                                            <b>{status.label}</b>
                                            <span>{status.detail}</span>
                                        </div>
                                        <div
                                            className={`${styles.track}${status.fraction === null ? ` ${styles.indeterminate}` : ''}`}
                                            role="progressbar"
                                            aria-label="Upload progress"
                                            aria-valuemin={0}
                                            aria-valuemax={100}
                                            aria-valuenow={
                                                status.fraction === null
                                                    ? undefined
                                                    : Math.floor(
                                                          status.fraction * 100
                                                      )
                                            }
                                        >
                                            <i
                                                style={{
                                                    width:
                                                        status.fraction === null
                                                            ? undefined
                                                            : `${status.fraction * 100}%`,
                                                }}
                                            />
                                        </div>
                                    </div>
                                )}
                                <ul
                                    className={styles.rows}
                                    aria-busy={!!isLoading}
                                >
                                    {PLATFORM_KEYS.map((k) => {
                                        const f = files[k];
                                        const cls = [
                                            styles.row,
                                            f ? styles.added : '',
                                            just === k ? styles.just : '',
                                            target === k ? styles.target : '',
                                        ]
                                            .filter(Boolean)
                                            .join(' ');
                                        return (
                                            <li
                                                key={k}
                                                className={cls}
                                                style={{
                                                    ['--pc' as string]:
                                                        COLOR[k],
                                                }}
                                                onClick={() =>
                                                    inputs.current[k]?.click()
                                                }
                                                onDragOver={(e) => {
                                                    e.preventDefault();
                                                    setTarget(k);
                                                }}
                                                onDrop={(e) => onDrop(e, k)}
                                            >
                                                <span className={styles.mark}>
                                                    <i
                                                        className={styles.dot}
                                                        style={{
                                                            background:
                                                                COLOR[k],
                                                        }}
                                                    />
                                                    <Check />
                                                </span>
                                                <div className={styles.main}>
                                                    <span
                                                        className={styles.name}
                                                    >
                                                        {PLATFORMS[k].name}
                                                    </span>
                                                    <span
                                                        className={styles.file}
                                                    >
                                                        {f ? (
                                                            f.name
                                                        ) : (
                                                            <>
                                                                {
                                                                    ACCEPT[k]
                                                                        .expected
                                                                }{' '}
                                                                <span
                                                                    className={
                                                                        styles.alt
                                                                    }
                                                                >
                                                                    or{' '}
                                                                    {
                                                                        ACCEPT[
                                                                            k
                                                                        ].alt
                                                                    }
                                                                </span>
                                                            </>
                                                        )}
                                                    </span>
                                                    <span
                                                        className={
                                                            styles.status
                                                        }
                                                    >
                                                        {f
                                                            ? `Added · ${formatBytes(f.size)}`
                                                            : 'Not added yet'}
                                                    </span>
                                                </div>
                                                <button
                                                    type="button"
                                                    className={`${styles.pill} ${styles.sm}`}
                                                    aria-label={`${f ? 'Replace' : 'Add'} ${PLATFORMS[k].name} file`}
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        inputs.current[
                                                            k
                                                        ]?.click();
                                                    }}
                                                >
                                                    {f ? 'Replace' : 'Add file'}
                                                </button>
                                                <input
                                                    ref={(el) => {
                                                        inputs.current[k] = el;
                                                    }}
                                                    type="file"
                                                    accept={ACCEPT[k].exts.join(
                                                        ','
                                                    )}
                                                    hidden
                                                    onClick={(e) =>
                                                        e.stopPropagation()
                                                    }
                                                    onChange={(e) => {
                                                        const file =
                                                            e.target.files?.[0];
                                                        if (file)
                                                            attach(k, file);
                                                        e.target.value = '';
                                                    }}
                                                />
                                            </li>
                                        );
                                    })}
                                </ul>
                                {notice && (
                                    <div
                                        className={styles.notice}
                                        role="status"
                                    >
                                        {notice}
                                    </div>
                                )}
                            </div>
                        </section>
                    </div>

                    <footer className={styles.foot}>
                        <div className={styles.legal}>
                            <svg
                                width="14"
                                height="14"
                                viewBox="0 0 14 14"
                                aria-hidden
                            >
                                <path
                                    d="M7 1 L12 3 V7 C12 10 9.5 12.5 7 13 C4.5 12.5 2 10 2 7 V3 Z"
                                    fill="none"
                                    stroke="var(--am-ink-dim)"
                                    strokeWidth="1.2"
                                />
                            </svg>
                            <p>
                                Your files build your mirror and nothing else.
                                Delete them, and the mirror, at any time.
                                <small>{PLATFORM_DISCLAIMER}</small>
                            </p>
                        </div>
                        <button
                            type="button"
                            className={`${styles.pill} ${styles.solid}`}
                            disabled={ready === 0 || !!isLoading}
                            onClick={onProceed}
                        >
                            {isLoading
                                ? status?.fraction === null
                                    ? 'Reading…'
                                    : 'Uploading…'
                                : 'Explore the mirror'}{' '}
                            <span aria-hidden>→</span>
                        </button>
                    </footer>
                </div>
            </div>
        </main>
    );
}

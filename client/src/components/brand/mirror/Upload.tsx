'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';

import Atmosphere from './Atmosphere';
import Mark from './Mark';
import PlatformGlyph from './PlatformGlyph';
import { PLATFORMS, PLATFORM_DISCLAIMER, PLATFORM_KEYS, type PlatformKey } from '@/lib/brand/mirror/cloud';
import styles from './Upload.module.css';

/**
 * Algorithmic Mirror — upload (ADR-074), screen 2 of the handoff, over the
 * existing social-media door. The handlers are the same `useDatasetUpload`
 * ones the platform's tab uses: a file per platform, then one POST to
 * /merge_social_media_files_to_sparse_csv and on to /upload-progress.
 *
 * What the handoff shows that the engine does not do is left out honestly:
 * the pipeline runs after "Explore the map", not while files land, so the
 * five stages are listed as what will happen (their descriptions verbatim,
 * including the Harmonise explanation) with no invented live counts, and
 * there is no "records harmonised so far" preview. Accepted formats are
 * exactly what the server parses; .zip is not.
 */

interface MirrorUploadProps {
    onSocialMediaFileDrop: (platform: PlatformKey) => (files: File[]) => void;
    onProceed: () => void;
    isLoading?: boolean;
}

// What the server's parsers accept, per platform (main.py parse_* functions).
const ACCEPT: Record<PlatformKey, { exts: string[]; expected: string }> = {
    youtube: { exts: ['.json', '.html'], expected: 'watch-history.json' },
    tiktok: { exts: ['.json', '.txt'], expected: 'user_data.json' },
    netflix: { exts: ['.csv', '.numbers'], expected: 'ViewingActivity.csv' },
};

const STAGES = [
    { n: 'Parse', d: 'read every record from three very different file formats' },
    { n: 'Enrich', d: 'fetch the titles and descriptions the exports leave out' },
    {
        n: 'Harmonise',
        d: 'Netflix synopses, TikTok captions and YouTube descriptions are written very differently, even about the same subject. This step rewrites them into one common form so the map clusters by meaning instead of by platform.',
    },
    { n: 'Embed', d: 'turn each harmonised description into a vector' },
    { n: 'Reduce', d: 'project to two dimensions and name the clusters' },
];

/** Route a dropped file to a platform by its name/extension; null if unclear. */
export function detectPlatform(file: File): PlatformKey | null {
    const name = file.name.toLowerCase();
    const ext = name.slice(name.lastIndexOf('.'));
    if (ext === '.html') return 'youtube';
    if (ext === '.txt') return 'tiktok';
    if (ext === '.csv' || ext === '.numbers') return 'netflix';
    if (ext === '.json') {
        if (name.includes('watch-history') || name.includes('youtube')) return 'youtube';
        if (name.includes('user_data') || name.includes('tiktok')) return 'tiktok';
    }
    return null;
}

function formatBytes(n: number): string {
    if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export default function MirrorUpload({ onSocialMediaFileDrop, onProceed, isLoading }: MirrorUploadProps) {
    const [files, setFiles] = useState<Partial<Record<PlatformKey, File>>>({});
    const [dragOver, setDragOver] = useState(false);
    const [notice, setNotice] = useState<string | null>(null);
    const [helpOpen, setHelpOpen] = useState(false);
    const inputs = useRef<Partial<Record<PlatformKey, HTMLInputElement | null>>>({});
    const helpBody = useRef<HTMLDListElement>(null);

    // On a short screen the steps open below the fold of the scrolling
    // middle, so the click would look like it did nothing: bring them in.
    useEffect(() => {
        if (!helpOpen) return;
        const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
        helpBody.current?.scrollIntoView?.({ block: 'nearest', behavior: reduce ? 'auto' : 'smooth' });
    }, [helpOpen]);

    const attach = useCallback(
        (platform: PlatformKey, file: File) => {
            const ext = file.name.toLowerCase().slice(file.name.lastIndexOf('.'));
            if (!ACCEPT[platform].exts.includes(ext)) {
                setNotice(`${PLATFORMS[platform].name} exports are ${ACCEPT[platform].exts.join(' or ')} files.`);
                return;
            }
            setNotice(null);
            setFiles((prev) => ({ ...prev, [platform]: file }));
            onSocialMediaFileDrop(platform)([file]);
        },
        [onSocialMediaFileDrop],
    );

    const onDrop = useCallback(
        (e: React.DragEvent) => {
            e.preventDefault();
            setDragOver(false);
            const dropped = Array.from(e.dataTransfer.files || []);
            let unrouted = 0;
            for (const f of dropped) {
                const p = detectPlatform(f);
                if (p) attach(p, f);
                else unrouted++;
            }
            if (unrouted) setNotice("Couldn't tell which platform some files came from — use Add file on the row instead.");
        },
        [attach],
    );

    const ready = PLATFORM_KEYS.filter((k) => files[k]).length;

    return (
        <main className={styles.screen}>
            <Atmosphere seed={9} intensity={0.65} />

            <header className={styles.top}>
                <div className={styles.crumb}>
                    <Mark size={22} />
                    <span className={styles.crumbDim}>Algorithmic Mirror</span>
                    <span className={styles.crumbSep}>/</span>
                    <span>new map</span>
                </div>
                <div className={styles.rail}>
                    <span className={styles.railActive}>01 — UPLOAD</span>
                    <i />
                    <span>02 — PROCESS</span>
                    <i />
                    <span>03 — EXPLORE</span>
                </div>
            </header>

            <div className={styles.grid}>
                <section className={styles.left}>
                    <div>
                        <div className={`am-mono ${styles.eyebrow}`}>01 · your data exports</div>
                        <h2 className={`am-serif ${styles.h2}`}>
                            Drop in the files the platforms <em>keep</em> on you.
                        </h2>
                        <p className={styles.body}>
                            Every platform is required to give you a copy of your own watch history. Request it,
                            then drag the files here — nothing is typed in by hand.
                        </p>
                    </div>

                    <div
                        className={`${styles.dropzone} ${dragOver ? styles.dropzoneActive : ''}`}
                        onDragOver={(e) => {
                            e.preventDefault();
                            setDragOver(true);
                        }}
                        onDragLeave={() => setDragOver(false)}
                        onDrop={onDrop}
                    >
                        <Mark size={30} glow="var(--am-cyan)" />
                        <div className={styles.dropTitle}>Drag your export files here</div>
                        <div className={`am-mono ${styles.dropHint}`}>or add a file per platform below · .json .html .txt .csv .numbers</div>
                    </div>

                    {notice && <div className={styles.notice}>{notice}</div>}

                    <ul className={styles.rows}>
                        {PLATFORM_KEYS.map((k) => {
                            const f = files[k];
                            return (
                                <li key={k} className={`${styles.row} ${f ? '' : styles.rowEmpty}`}>
                                    <PlatformGlyph id={k} size={22} />
                                    <div className={styles.rowMain}>
                                        <div className={styles.rowHead}>
                                            <span className={styles.rowName}>{PLATFORMS[k].name}</span>
                                            <span className={`am-mono ${styles.rowFile}`}>{f ? f.name : ACCEPT[k].expected}</span>
                                        </div>
                                        <div className={`am-mono ${styles.rowMeta} ${f ? styles.rowMetaReady : ''}`}>
                                            {f ? formatBytes(f.size) : 'not added yet'}
                                        </div>
                                    </div>
                                    <input
                                        ref={(el) => {
                                            inputs.current[k] = el;
                                        }}
                                        type="file"
                                        accept={ACCEPT[k].exts.join(',')}
                                        hidden
                                        onChange={(e) => {
                                            const file = e.target.files?.[0];
                                            if (file) attach(k, file);
                                            e.target.value = '';
                                        }}
                                    />
                                    {f ? (
                                        <button type="button" className={`am-mono ${styles.ready}`} onClick={() => inputs.current[k]?.click()} title="Replace file">
                                            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden>
                                                <path d="M2 6.4 L4.8 9 L10 3" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" strokeLinejoin="round" />
                                            </svg>
                                            READY
                                        </button>
                                    ) : (
                                        <button type="button" className={`am-pill ${styles.addFile}`} onClick={() => inputs.current[k]?.click()}>
                                            Add file
                                        </button>
                                    )}
                                </li>
                            );
                        })}
                    </ul>

                    <div className={styles.help}>
                        <button type="button" className={styles.helpLink} onClick={() => setHelpOpen((v) => !v)}>
                            How to request your export
                        </button>
                        <span className={`am-mono ${styles.helpEta}`}>youtube ≈ 2 days · tiktok ≈ 4 days · netflix instant</span>
                    </div>
                    {helpOpen && (
                        <dl ref={helpBody} className={styles.helpBody}>
                            <dt>YouTube</dt>
                            <dd>
                                Google Takeout → select only <em>YouTube and YouTube Music</em> → history → choose JSON.
                                You&rsquo;ll get <code>watch-history.json</code> (or the HTML version; both work).
                            </dd>
                            <dt>TikTok</dt>
                            <dd>
                                Settings and privacy → Account → Download your data → JSON. The archive contains{' '}
                                <code>user_data.json</code> (a TXT export also works).
                            </dd>
                            <dt>Netflix</dt>
                            <dd>
                                Account → Profile → Viewing activity → Download all. You&rsquo;ll get{' '}
                                <code>ViewingActivity.csv</code> immediately.
                            </dd>
                        </dl>
                    )}
                </section>

                <aside className={styles.right}>
                    <div className={`am-mono ${styles.stagesTitle}`}>processing · 5 stages</div>
                    <ol className={styles.stages}>
                        {STAGES.map((s) => (
                            <li key={s.n}>
                                <i className={styles.stageDot} />
                                <div>
                                    <div className={styles.stageName}>{s.n}</div>
                                    <div className={styles.stageDesc}>{s.d}</div>
                                </div>
                            </li>
                        ))}
                    </ol>
                    <p className={`am-mono ${styles.stagesNote}`}>starts when you continue · you&rsquo;ll watch it on the next screen</p>
                </aside>
            </div>

            <footer className={styles.foot}>
                <div className={styles.privacy}>
                    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden>
                        <path d="M7 1 L12 3 V7 C12 10 9.5 12.5 7 13 C4.5 12.5 2 10 2 7 V3 Z" fill="none" stroke="var(--am-cyan)" strokeWidth="1.2" />
                    </svg>
                    <span>
                        Your files build your map and nothing else. Delete them, and the map, at any time.
                        <span className={styles.disclaimer}>{PLATFORM_DISCLAIMER}</span>
                    </span>
                </div>
                <div className={styles.footRight}>
                    <span className={`am-mono ${styles.footCount}`}>{ready} of 3 platforms added</span>
                    <button
                        type="button"
                        className={`am-pill am-pill--primary ${styles.explore}`}
                        disabled={ready === 0 || !!isLoading}
                        onClick={onProceed}
                    >
                        {isLoading ? 'Uploading…' : 'Explore the map'}
                        <svg width="14" height="9" viewBox="0 0 15 9" aria-hidden>
                            <path d="M1 4.5 H13 M9.5 1 L13 4.5 L9.5 8" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                    </button>
                    <Link href="/app" className={styles.back}>
                        Home
                    </Link>
                </div>
            </footer>
        </main>
    );
}

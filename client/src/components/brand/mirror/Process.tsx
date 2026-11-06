'use client';

import Link from 'next/link';

import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';
import styles from './Process.module.css';

/**
 * Algorithmic Mirror processing screen (ADR-074), after
 * mirror-design/mirror-process.html, on /upload-progress. Presentation only:
 * UploadProgressClient keeps its upload, its slug poll and its redirects.
 *
 * What this page can honestly show is the first stage: the files are being
 * sent (with the browser's upload percent) or have been handed over and the
 * mirror is being registered. The page then goes home, where the mirror's
 * tile follows the remaining stages, so the later stages are listed as what
 * happens next, not animated with invented progress.
 */

const STAGES = [
    { k: 'parse', n: 'Parse', d: 'read every record from three very different file formats' },
    { k: 'enrich', n: 'Enrich', d: 'fetch the titles and descriptions the exports leave out' },
    {
        k: 'harmonize',
        n: 'Harmonize',
        d: 'Netflix synopses, TikTok captions and YouTube descriptions are written very differently, even about the same subject. This step rewrites them into one common form so the mirror clusters by meaning instead of by platform.',
    },
    { k: 'embed', n: 'Embed', d: 'turn each harmonized description into a vector' },
    { k: 'reduce', n: 'Reduce', d: 'project to two dimensions and name the clusters' },
];

export interface MirrorProcessProps {
    slug: string | null;
    /** True while this page is itself sending files (browser upload). */
    sending: boolean;
    /** Browser-reported upload percent while sending. */
    percent: number;
    /** No upload in progress and no mirror to wait for. */
    empty: boolean;
    secondsLeft: number;
    onHome: () => void;
}

export default function MirrorProcess({ slug, sending, percent, empty, secondsLeft, onHome }: MirrorProcessProps) {
    const pct = Math.max(0, Math.min(100, Math.round(percent)));
    const status = sending && pct < 100 ? `Sending · ${pct}%` : 'Running';

    return (
        <div className={styles.screen}>
            <div className={styles.page}>
                <header className={styles.top}>
                    <div className={styles.crumb}>
                        <Link href="/app" className={styles.brand}>
                            Algorithmic Mirror
                        </Link>
                    </div>
                </header>

                <div className={styles.body}>
                    <main className={styles.stage}>
                        <div className={styles.side}>
                            <div className={styles.lead}>
                                <h1>{empty ? 'Nothing to process.' : 'Building your mirror.'}</h1>
                                <p aria-live="polite">
                                    {empty
                                        ? secondsLeft > 0
                                            ? `No upload is in progress. Returning home in ${secondsLeft} s.`
                                            : 'Returning home now.'
                                        : "This takes a few minutes. Your home screen follows every stage, and we'll email you when it's ready."}
                                </p>
                                {!empty && slug && (
                                    <span className={styles.id}>
                                        <span className={styles.cap}>Mirror ID</span>
                                        <code>{slug}</code>
                                    </span>
                                )}
                            </div>

                            <div className={`${styles.glass} ${styles.count}`}>
                                <span className={styles.cap}>Stage</span>
                                <div className={styles.big}>
                                    {empty ? 0 : 1}
                                    <span>/5</span>
                                </div>
                                <div className={styles.segs} aria-hidden>
                                    {STAGES.map((s, i) => (
                                        <i key={s.k} className={!empty && i === 0 ? styles.active : ''} />
                                    ))}
                                </div>
                            </div>
                            <p className={styles.fine}>{PLATFORM_DISCLAIMER}</p>
                        </div>

                        <section className={styles.work} aria-label="Processing stages">
                            <div className={`${styles.glass} ${styles.stages}`}>
                                <ol>
                                    {STAGES.map((s, i) => {
                                        const active = !empty && i === 0;
                                        return (
                                            <li key={s.k} className={active ? styles.active : ''} data-k={s.k}>
                                                <span className={styles.mk}>{i + 1}</span>
                                                <div>
                                                    <b>{s.n}</b>
                                                    <p>{s.d}</p>
                                                    {active && (
                                                        <span className={styles.trace} aria-hidden>
                                                            <i style={{ background: 'var(--am-youtube)' }} />
                                                            <i style={{ background: 'var(--am-tiktok)' }} />
                                                            <i style={{ background: 'var(--am-netflix)' }} />
                                                        </span>
                                                    )}
                                                </div>
                                                <span className={styles.st}>{active ? status : ''}</span>
                                            </li>
                                        );
                                    })}
                                </ol>
                            </div>
                        </section>
                    </main>

                    <footer className={styles.bar}>
                        <div className={styles.legal}>
                            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden>
                                <path
                                    d="M7 1 L12 3 V7 C12 10 9.5 12.5 7 13 C4.5 12.5 2 10 2 7 V3 Z"
                                    fill="none"
                                    stroke="var(--am-ink-dim)"
                                    strokeWidth="1.2"
                                />
                            </svg>
                            <p>
                                Your files build your mirror and nothing else. Delete them, and the mirror, at any time.
                                <small>{PLATFORM_DISCLAIMER}</small>
                            </p>
                        </div>
                        <button type="button" className={`${styles.pill} ${styles.solid}`} onClick={onHome}>
                            Go to your mirrors <span aria-hidden>→</span>
                        </button>
                    </footer>
                </div>
            </div>
            <p className={styles.sr} aria-live="polite">
                {empty ? '' : `Stage 1 of 5: Parse. ${status}`}
            </p>
        </div>
    );
}

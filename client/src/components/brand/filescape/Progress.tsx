'use client';

import styles from './Progress.module.css';

/**
 * filescape — "building your landscape" (ADR-074), the screen
 * `/upload-progress` shows after the New Landscape sheet creates one. Same
 * layout as that sheet: app glyph, centred title, one glass card. The
 * polling and the redirects live in the page; this only presents them.
 *
 * It says what filescape actually does: the files are read in place, the
 * home screen's tile carries the progress, and no email is sent (the
 * platform screen promises one).
 */
export default function FilescapeProgress({
    slug,
    secondsLeft,
    showCountdown,
    onHome,
}: {
    slug: string | null;
    secondsLeft: number;
    /** The page is about to return home by itself. */
    showCountdown: boolean;
    onHome: () => void;
}) {
    return (
        <main className={styles.sheet} data-testid="filescape-progress">
            <div className="fs-wash" />
            <section className={styles.column}>
                <header className={styles.head}>
                    <img
                        className={styles.appIcon}
                        src="/brand/filescape/glyph.svg"
                        alt=""
                        width={52}
                        height={52}
                    />
                    <h1 className={styles.title}>Building your landscape</h1>
                    <p className={styles.sub}>
                        Your files are being read where they are, then embedded and
                        clustered. This can take a few minutes.
                    </p>
                </header>

                <div className={`fs-glass ${styles.card}`}>
                    <div className={styles.status} role="status">
                        <span className={styles.spinner} aria-hidden />
                        <span>Working…</span>
                        {slug && <span className={`fs-mono ${styles.slug}`}>{slug}</span>}
                    </div>
                    <ul className={styles.list}>
                        <li>You can leave this screen; the build carries on in the background.</li>
                        <li>The new tile on the home screen shows progress and opens when it is done.</li>
                        <li>Files stay where they are on your Mac.</li>
                    </ul>
                </div>

                {showCountdown && (
                    <p className={styles.countdown}>
                        Returning to your landscapes in{' '}
                        <span className="fs-mono">{secondsLeft}</span> s.
                    </p>
                )}

                <button type="button" className={`fs-btn-accent ${styles.home}`} onClick={onHome}>
                    Back to landscapes
                </button>

                {/* Step 2 of 3 (pick → processing → explore), as on the sheet. */}
                <div className={styles.dots} aria-hidden>
                    <span className={styles.dot} />
                    <span className={styles.dotActive} />
                    <span className={styles.dot} />
                </div>
            </section>
        </main>
    );
}

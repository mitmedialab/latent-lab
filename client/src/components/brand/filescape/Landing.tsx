'use client';

import { useMemo } from 'react';

import {
    TERRAIN_INK,
    buildTerrainPaths,
    scatterPoints,
    type TerrainSeed,
} from '@/lib/brand/terrain';
import styles from './Landing.module.css';

/**
 * Filescape web landing (ADR-074) — screen 1 of the filescape design
 * handoff. This is
 * the whole of filescape on the web: a marketing page and a download
 * button. The product is the DMG.
 *
 * Copy is the handoff's, minus what the product cannot back: there is no
 * film, so no "Watch the 90-second film"; the fine print states what the
 * DMG actually is (Apple silicon, macOS 11 or later, offline with local
 * models) rather than the handoff's placeholder size and OS; and the
 * privacy section says what happens when a cloud provider is chosen. The
 * nav links point at real sections on this page.
 */

/**
 * The page credits the engine by name in two places. When the build names
 * an engine deployment (`NEXT_PUBLIC_LATENTLAB_ENGINE_URL`) both mentions
 * link to it; otherwise they are plain text and the sentences read the same.
 */
function EngineName({ href, className }: { href: string | undefined; className: string }) {
    if (!href) return <>Latent Lab</>;
    return (
        <a className={className} href={href} target="_blank" rel="noopener noreferrer">
            Latent Lab
        </a>
    );
}

/**
 * What the DMG bundles, and under which licenses. Linked beside the download
 * button: the app carries Versity Gateway, PostgreSQL and other third-party software.
 */
const NOTICES_URL =
    'https://github.com/mitmedialab/latent-lab/blob/main/electron-app/THIRD-PARTY-NOTICES.md';

interface LandingProps {
    /** Published DMG URL from the deployment (`FILESCAPE_DMG_URL`), or null. */
    downloadUrl: string | null;
}

// Hero illustration seeds from the handoff (1120×420 field). Decorative.
const HERO_SEEDS: Array<TerrainSeed & { n: number; tone: string; label?: string }> = [
    { x: 250, y: 210, sx: 62, sy: 50, w: 1.0, n: 150, tone: '#679A6C', label: 'neural translation' },
    { x: 362, y: 132, sx: 44, sy: 36, w: 0.66, n: 70, tone: '#86B07A' },
    { x: 486, y: 120, sx: 46, sy: 38, w: 0.76, n: 82, tone: '#4FA0A8', label: 'graph networks' },
    { x: 600, y: 196, sx: 44, sy: 38, w: 0.62, n: 64, tone: '#6FB3B8' },
    { x: 660, y: 292, sx: 56, sy: 46, w: 0.92, n: 118, tone: '#4A7DBF', label: 'multitask learning' },
    { x: 512, y: 262, sx: 50, sy: 40, w: 0.68, n: 76, tone: '#3E6C9E' },
    { x: 396, y: 322, sx: 48, sy: 38, w: 0.72, n: 80, tone: '#DA9E52', label: 'perceptrons' },
    { x: 812, y: 214, sx: 44, sy: 38, w: 0.64, n: 66, tone: '#C9704F', label: 'privacy & on-device' },
    { x: 940, y: 118, sx: 26, sy: 22, w: 0.34, n: 20, tone: '#8E7F9E' },
];
const HERO_W = 1120;
const HERO_H = 420;

interface Bloom {
    x: number;
    y: number;
    r: number;
    c: string;
    o: number;
}

/** Blurred radial blooms in the cluster tones — what the glass bends. */
function Wash({ blooms, w, h }: { blooms: Bloom[]; w: number; h: number }) {
    return (
        <div className={styles.wash} aria-hidden>
            {blooms.map((b, i) => (
                <span
                    key={i}
                    className={styles.bloom}
                    style={{
                        left: `${((b.x - b.r / 2) / w) * 100}%`,
                        top: `${((b.y - b.r / 2) / h) * 100}%`,
                        width: `${(b.r / w) * 100}%`,
                        height: `${(b.r / h) * 100}%`,
                        background: `radial-gradient(closest-side, ${b.c}, transparent)`,
                        opacity: b.o,
                    }}
                />
            ))}
        </div>
    );
}

function Glyph({ size = 20 }: { size?: number }) {
    return <img src="/brand/filescape/glyph.svg" width={size} height={size} alt="" className={styles.glyph} />;
}

function ProductWindow() {
    const contours = useMemo(() => buildTerrainPaths(HERO_SEEDS, HERO_W, HERO_H, { step: 8 }), []);
    const points = useMemo(() => scatterPoints(HERO_SEEDS), []);
    const labelled = HERO_SEEDS.filter((s) => s.label);
    return (
        <div className={styles.product} aria-hidden>
            <Wash
                w={HERO_W}
                h={HERO_H}
                blooms={[
                    { x: 300, y: 210, r: 480, c: 'rgba(103,154,108,0.16)', o: 0.7 },
                    { x: 760, y: 300, r: 460, c: 'rgba(74,125,191,0.16)', o: 0.7 },
                ]}
            />
            <svg className={styles.terrain} viewBox={`0 0 ${HERO_W} ${HERO_H}`} preserveAspectRatio="xMidYMin slice">
                {contours.map((c, i) => (
                    <path
                        key={i}
                        d={c.d}
                        fill="none"
                        stroke={TERRAIN_INK}
                        strokeOpacity={0.13 + c.level * 0.019}
                        strokeWidth={c.level < 3 ? 0.75 : 0.9}
                        strokeLinejoin="round"
                    />
                ))}
                {points.map((p, i) => (
                    <circle key={i} cx={p.x} cy={p.y} r={p.r} fill={p.tone} opacity={p.core ? 0.92 : 0.66} />
                ))}
                {/* Selection ring on the multitask-learning cluster */}
                <circle cx="660" cy="292" r="19" fill="#0071E3" opacity="0.10" />
                <circle cx="660" cy="292" r="10" fill="none" stroke="#0071E3" strokeWidth="1.7" />
                <circle cx="660" cy="292" r="2.8" fill="#0071E3" />
                {labelled.map((s) => (
                    <text
                        key={s.label}
                        x={s.x}
                        y={s.y - (s.sy ?? s.sx) * 1.2}
                        textAnchor="middle"
                        className={styles.terrainLabel}
                    >
                        {s.label}
                    </text>
                ))}
            </svg>
            {/* Same glass toolbar material as the app */}
            <div className={styles.productBar}>
                <span className={styles.light} style={{ background: '#FF5F57' }} />
                <span className={styles.light} style={{ background: '#FEBC2E' }} />
                <span className={styles.light} style={{ background: '#28C840' }} />
                <div className={styles.productSearchWrap}>
                    <div className={styles.productSearch}>
                        <svg width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="#79808C" strokeWidth="1.5">
                            <circle cx="6" cy="6" r="4" />
                            <path d="M9 9 L12.5 12.5" />
                        </svg>
                        Search by meaning
                    </div>
                </div>
                <div style={{ width: 56 }} />
            </div>
        </div>
    );
}

function DownloadButton({ url, className, children }: { url: string | null; className: string; children: React.ReactNode }) {
    if (url) {
        return (
            <a className={`fs-btn-accent ${className}`} href={url}>
                {children}
            </a>
        );
    }
    // No published build yet: say so, never a dead link.
    return (
        <span className={`fs-btn-clear ${className} ${styles.soon}`} aria-disabled title="The download isn't published yet">
            Download coming soon
        </span>
    );
}

export default function FilescapeLanding({ downloadUrl }: LandingProps) {
    const engineUrl = process.env.NEXT_PUBLIC_LATENTLAB_ENGINE_URL?.trim() || undefined;
    return (
        <div className={styles.page}>
            <Wash
                w={1440}
                h={900}
                blooms={[
                    { x: 260, y: 120, r: 760, c: 'rgba(103,154,108,0.20)', o: 0.7 },
                    { x: 1180, y: 190, r: 820, c: 'rgba(74,125,191,0.22)', o: 0.75 },
                    { x: 720, y: -40, r: 700, c: 'rgba(79,160,168,0.16)', o: 0.7 },
                    { x: 980, y: 560, r: 620, c: 'rgba(218,158,82,0.12)', o: 0.55 },
                ]}
            />
            <div className={styles.grid} aria-hidden />
            <div className={styles.pool} aria-hidden />

            <nav className={`fs-glass ${styles.nav}`} aria-label="filescape">
                <a className={styles.brand} href="#overview">
                    <Glyph />
                    <span>filescape</span>
                </a>
                <div className={styles.links}>
                    <a href="#overview">Overview</a>
                    <a href="#sources">Sources</a>
                    <a href="#how-it-works">How it works</a>
                    <a href="#privacy">Privacy</a>
                    <a href="#research">Research</a>
                </div>
                <DownloadButton url={downloadUrl} className={styles.navButton}>
                    Download
                </DownloadButton>
            </nav>

            <header id="overview" className={styles.hero}>
                <div className={styles.eyebrow}>filescape for macOS</div>
                <h1 className={styles.h1}>
                    Beyond folders. Beyond search.
                    <br />
                    <span className={styles.h1Gradient}>A living map of everything you keep.</span>
                </h1>
                <p className={styles.lede}>
                    Filescape turns any folder — and your Apple Mail — into a semantic terrain: documents,
                    images, notes and messages settling into a landscape you can read at a glance.
                    Entirely on your Mac.
                </p>
                <div className={styles.ctas}>
                    <DownloadButton url={downloadUrl} className={styles.cta}>
                        Download for macOS
                    </DownloadButton>
                </div>
                <div className={styles.fine}>
                    Apple silicon · macOS 11 or later · offline with local models ·{' '}
                    <a href={NOTICES_URL} target="_blank" rel="noopener noreferrer">
                        Third-party notices
                    </a>
                </div>
            </header>

            {/* Markers are one neutral ink, not cluster tones: coloured dots here
                read as a legend for the map below, which they are not. */}
            <div className={styles.chips}>
                <span className={`fs-glass fs-glass--flush ${styles.chip}`}>
                    <i />
                    On-device embeddings
                </span>
                <span className={`fs-glass fs-glass--flush ${styles.chip}`}>
                    <i />
                    Contoured by density
                </span>
                <span className={`fs-glass fs-glass--flush ${styles.chip}`}>
                    <i />
                    Watches your folders
                </span>
                <span className={`fs-glass fs-glass--flush ${styles.chip}`}>
                    <i />
                    Maps your Apple Mail
                </span>
            </div>

            <ProductWindow />

            <section id="sources" className={styles.section}>
                <h2 className={styles.h2}>What you can map</h2>
                <div className={styles.sources}>
                    <div className={`fs-glass ${styles.source}`}>
                        <h3 className={styles.sourceTitle}>Folders</h3>
                        <p className={styles.sourceBody}>
                            Choose any folder on your Mac. PDFs, Word, PowerPoint and Excel files, Markdown,
                            code and images each become a point, with the file&rsquo;s folder, type and size
                            beside it to colour and filter by. Add, edit, move or delete a file and the map
                            follows.
                        </p>
                    </div>
                    <div className={`fs-glass ${styles.source}`}>
                        <h3 className={styles.sourceTitle}>Apple Mail</h3>
                        <p className={styles.sourceBody}>
                            Map the mail the Mail app keeps on your Mac: one point per message, coloured by
                            the mailbox you filed it in, with sender, subject, thread and date beside it.
                            New and refiled mail appears as it arrives. Filescape only reads — it never
                            changes your mail, and it does not open attachments.
                        </p>
                        <p className={styles.sourceNote}>
                            macOS asks you to allow this once: System Settings → Privacy &amp; Security → Full
                            Disk Access.
                        </p>
                    </div>
                </div>
            </section>

            <section id="how-it-works" className={styles.section}>
                <h2 className={styles.h2}>How it works</h2>
                {/* Each row is a two-column grid (badge | sentence), so the sentence
                    must be ONE element. A bare text node after <strong> becomes a
                    third grid item and wraps into the 28px badge column, one word
                    per line. */}
                <ol className={styles.steps}>
                    <li>
                        <span className={styles.stepN}>1</span>
                        <p className={styles.stepBody}>
                            <strong>Reads locally.</strong> Point filescape at a folder, or at your Apple Mail.
                            Files and messages stay where they are; it reads them in place and keeps a small
                            index on your Mac.
                        </p>
                    </li>
                    <li>
                        <span className={styles.stepN}>2</span>
                        <p className={styles.stepBody}>
                            <strong>Embeds.</strong> Each document or message becomes a vector — by default with a local
                            model running on your Mac, or with a provider you choose.
                        </p>
                    </li>
                    <li>
                        <span className={styles.stepN}>3</span>
                        <p className={styles.stepBody}>
                            <strong>Contours by density.</strong> A 2D projection lays the vectors out as
                            terrain, with contour lines where documents cluster and a label on each cluster.
                        </p>
                    </li>
                </ol>
            </section>

            <section id="privacy" className={styles.section}>
                <h2 className={styles.h2}>Privacy</h2>
                <p className={styles.body}>
                    Your files and your mail never leave your Mac. Filescape indexes them in place, and
                    with the default local models nothing is sent anywhere. If you choose a cloud provider
                    for embeddings, the content being embedded — including the text of your messages — is
                    sent to that provider, and nothing else is; the app tells you before it maps your mail.
                </p>
            </section>

            <section id="research" className={styles.section}>
                <h2 className={styles.h2}>Research</h2>
                <p className={styles.body}>
                    Filescape is built on the{' '}
                    <EngineName href={engineUrl} className={styles.inlineLink} /> engine from the{' '}
                    <a
                        className={styles.inlineLink}
                        href="https://www.media.mit.edu/groups/viral-communications/overview/"
                        target="_blank"
                        rel="noopener noreferrer"
                    >
                        Viral Communications Group at the MIT Media Lab
                    </a>
                    .
                </p>
            </section>

            <footer className={styles.footer}>
                <Glyph size={16} />
                <span>filescape</span>
                <span className={styles.footerSep}>·</span>
                <span>
                    Built on the <EngineName href={engineUrl} className={styles.footerLink} /> engine
                </span>
            </footer>
        </div>
    );
}

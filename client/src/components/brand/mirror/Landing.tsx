'use client';

import Link from 'next/link';

import Atmosphere from './Atmosphere';
import Mark from './Mark';
import PlatformGlyph from './PlatformGlyph';
import SampleCloud from './SampleCloud';
import { PLATFORMS, PLATFORM_DISCLAIMER, PLATFORM_KEYS } from '@/lib/brand/mirror/cloud';
import styles from './Landing.module.css';

/**
 * Algorithmic Mirror landing (ADR-074) — screen 1 of the handoff. The
 * product is the hero image: a sample map dimmed behind the type.
 *
 * Copy is the handoff's. "Explore a sample map" renders only when the
 * deployment names a public sample dataset; nothing here promises what the
 * engine cannot do.
 */
export default function MirrorLanding({ sampleDatasetSlug }: { sampleDatasetSlug: string | null }) {
    return (
        <div className={styles.page}>
            <Atmosphere seed={3} />
            <div className={styles.heroMap}>
                <SampleCloud labelMin={90} labelOpacity={0.4} className={styles.cloud} />
            </div>
            <div className={styles.scrim} aria-hidden />

            <header className={styles.nav}>
                <Link href="#top" className={styles.brand}>
                    <Mark size={30} animate />
                    <span>Algorithmic Mirror</span>
                </Link>
                <nav className={styles.links}>
                    <a href="#how-it-works">How it works</a>
                    <a href="#research">Research</a>
                    <a href="#privacy">Privacy</a>
                    <Link href="/app" className="am-pill">
                        Open the app
                    </Link>
                </nav>
            </header>

            <section id="top" className={styles.hero}>
                <div className={`am-mono ${styles.eyebrow}`}>MIT Media Lab × Oxford Internet Institute · built on Latent Lab</div>
                <h1 className={`am-serif ${styles.h1}`}>
                    See the <em>reflection</em> of your digital diet.
                </h1>
                <p className={styles.lede}>
                    YouTube, TikTok and Netflix have been building a profile of you for years. Algorithmic
                    Mirror turns your own data export into a map of everything you&rsquo;ve watched — the
                    same material the algorithms read, arranged so that you can read it too.
                </p>
                <div className={styles.ctas}>
                    <Link href="/upload" className={`am-pill am-pill--primary ${styles.primary}`}>
                        Upload your data
                        <svg width="15" height="9" viewBox="0 0 15 9" aria-hidden>
                            <path d="M1 4.5 H13 M9.5 1 L13 4.5 L9.5 8" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                    </Link>
                    {sampleDatasetSlug && (
                        <Link href={`/${sampleDatasetSlug}`} className={styles.sample}>
                            Explore a sample map
                        </Link>
                    )}
                </div>
                <div className={`am-mono ${styles.hint}`}>request your export · drag the files in · about 10 minutes</div>
            </section>

            <div className={styles.band}>
                <div className={styles.bandLeft}>
                    <span className={`am-mono ${styles.bandLabel}`}>reads exports from</span>
                    <div className={styles.platforms}>
                        {PLATFORM_KEYS.map((k) => (
                            <span key={k} className={styles.platform}>
                                <PlatformGlyph id={k} size={18} />
                                {PLATFORMS[k].name}
                            </span>
                        ))}
                    </div>
                </div>
            </div>

            <section id="how-it-works" className={styles.section}>
                <h2 className={`am-serif ${styles.h2}`}>
                    How it <em>works</em>
                </h2>
                <ol className={styles.steps}>
                    <li>
                        <strong>Parse.</strong> Every record is read from three very different export formats.
                    </li>
                    <li>
                        <strong>Enrich.</strong> The titles and descriptions the exports leave out are fetched.
                    </li>
                    <li>
                        <strong>Harmonise.</strong> Netflix synopses, TikTok captions and YouTube descriptions
                        are written very differently, even about the same subject. This step rewrites them into
                        one common form so the map clusters by meaning instead of by platform.
                    </li>
                    <li>
                        <strong>Embed.</strong> Each harmonised description becomes a vector.
                    </li>
                    <li>
                        <strong>Reduce.</strong> The vectors are projected to two dimensions and the clusters are
                        named.
                    </li>
                </ol>
            </section>

            <section id="research" className={styles.section}>
                <h2 className={`am-serif ${styles.h2}`}>
                    A <em>research</em> instrument
                </h2>
                <p className={styles.body}>
                    Algorithmic Mirror is a project of the MIT Media Lab and the Oxford Internet
                    Institute, built on the{' '}
                    <a
                        className={styles.inlineLink}
                        href="https://www.media.mit.edu/groups/viral-communications/overview/"
                        target="_blank"
                        rel="noopener noreferrer"
                    >
                        Latent Lab
                    </a>{' '}
                    engine.
                </p>
            </section>

            <section id="privacy" className={styles.section}>
                <h2 className={`am-serif ${styles.h2}`}>
                    Your files build your map and <em>nothing else</em>.
                </h2>
                <p className={styles.body}>
                    The exports you upload are used to build your map. You can delete them, and the map, at
                    any time from your home screen. This map shows what you watched, not who you are.
                </p>
            </section>

            <footer className={styles.disclaimer}>{PLATFORM_DISCLAIMER}</footer>
        </div>
    );
}

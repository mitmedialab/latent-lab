'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSession } from 'next-auth/react';

import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';
import {
    DOWNLOAD_CHECKED,
    DOWNLOAD_TIPS,
    OTHER_DOWNLOAD_GROUPS,
    OTHER_DOWNLOADS,
    PLATFORM_DOWNLOADS,
} from '@/lib/brand/mirror/downloadGuide';
import { SCENES, startHeroMirror, startResearchStage } from './landingCanvas';
import styles from './Landing.module.css';

/**
 * Algorithmic Mirror landing (ADR-074), after mirror-design/mirror-landing.html:
 * a full-bleed hero over a growing sample mirror, the pinned Research story
 * (12 scroll steps over one map), How it works, People, privacy and footer.
 *
 * The page is its own scroll container (the app shell keeps
 * `body { overflow: hidden }` for the map), so the Research pin reads the
 * container's scroll, not the window's. "Explore a sample map" renders only
 * when the deployment names a public sample dataset.
 */

const GROUP = [0, 0, 0, 0, 1, 1, 1, 2, 2, 2, 2, 3];

type Step =
    | { kind: 'text'; text: string }
    | { kind: 'stat'; n: number; text: string; quote: string; who: string }
    | { kind: 'paper' };

const STEPS: Step[] = [
    {
        kind: 'text',
        text: '27 adolescents, aged 12 to 16, exported their own data from YouTube, TikTok and Netflix.',
    },
    {
        kind: 'text',
        text: 'Most expected a couple of years of history. Some had viewing records reaching back to when they were four.',
    },
    {
        kind: 'text',
        text: 'Every video, clustered by topic, laid out as a map of their attention.',
    },
    { kind: 'text', text: 'All eight years fit in one picture.' },
    {
        kind: 'text',
        text: 'They could explore it at every scale, starting with the whole feed.',
    },
    {
        kind: 'text',
        text: 'Then they could zoom in to the themes their interests had grouped into.',
    },
    {
        kind: 'text',
        text: 'And down to a single video, and when they had watched it.',
    },
    {
        kind: 'stat',
        n: 22,
        text: 'recognized themselves in the mirror',
        quote: "It's interesting because I knew the algorithm and that it was there and influencing me, but I didn't realize that it could be taken and mirrored to such an extent.",
        who: 'Participant, age 14',
    },
    {
        kind: 'stat',
        n: 19,
        text: 'saw their interests had shifted over time',
        quote: 'I feel like my online consumption often plays a role in character development as well.',
        who: 'Participant, age 13',
    },
    {
        kind: 'stat',
        n: 15,
        text: 'wanted to watch their tastes form and fade',
        quote: 'They should let you see your own data and let you control it and look around in it.',
        who: 'Participant, age 16',
    },
    {
        kind: 'stat',
        n: 11,
        text: 'recognized the trade-off between control and convenience',
        quote: "We are using specific platforms for specific purposes. I wouldn't want my Netflix shared. Don't want them to mix up.",
        who: 'Participant, age 14',
    },
    { kind: 'paper' },
];

const HOW = [
    {
        title: 'Read your exports',
        body: 'Every record is read from three very different export formats, and the titles and descriptions the exports leave out are fetched.',
        // 9×9 pixel icons; each string is one row.
        icon: [
            'XXXXXX...',
            'X....XX..',
            'X....XXX.',
            'X......X.',
            'X.XXXX.X.',
            'X......X.',
            'X.XXXX.X.',
            'X......X.',
            'XXXXXXXX.',
        ],
    },
    {
        title: 'Find the meaning',
        body: 'Synopses, captions and descriptions are rewritten into one form, then turned into vectors, so videos group by what they are about, not by platform.',
        icon: [
            '....X....',
            '....X....',
            '..X.X.X..',
            '...XXX...',
            'XXXX.XXXX',
            '...XXX...',
            '..X.X.X..',
            '....X....',
            '....X....',
        ],
    },
    {
        title: 'Draw your mirror',
        body: 'The vectors are laid out in two dimensions and every cluster is named. The result is a map of your attention you can explore at every scale.',
        icon: [
            'X.....X..',
            '...X.....',
            'X.X...X.X',
            '...X.X...',
            '.X...X...',
            'X..X...X.',
            '..X.X....',
            '.X.....X.',
            'X...X....',
        ],
    },
];

const PEOPLE = [
    {
        slug: 'yui-kondo',
        name: 'Yui Kondo',
        title: "Master's Student, MIT Media Lab",
    },
    {
        slug: 'kevin-dunnell',
        name: 'Kevin Dunnell',
        title: 'PhD, MIT Media Lab',
    },
    {
        slug: 'isobel-voysey',
        name: 'Isobel Voysey',
        title: 'Postdoctoral Researcher, University of Oxford',
    },
    {
        slug: 'qing-xiao',
        name: 'Qing Xiao',
        title: 'PhD candidate, Carnegie Mellon University',
    },
    {
        slug: 'jun-zhao',
        name: 'Jun Zhao',
        title: 'Senior Researcher, Oxford Child-centred AI Lab, Department of Computer Science, University of Oxford',
    },
    {
        slug: 'luc-rocher',
        name: 'Luc Rocher',
        title: 'Associate Professor, Oxford Internet Institute, University of Oxford',
    },
    {
        slug: 'andy-lippman',
        name: 'Andy Lippman',
        title: 'Senior Research Scientist, MIT Media Lab',
    },
];

function PixelIcon({ rows }: { rows: string[] }) {
    return (
        <svg
            className={styles.ico}
            viewBox="0 0 9 9"
            aria-hidden
            shapeRendering="crispEdges"
            fill="currentColor"
        >
            {rows.flatMap((row, y) =>
                row.split('').map((ch, x) =>
                    ch === 'X' ? (
                        <rect
                            key={`${x}-${y}`}
                            x={x}
                            y={y}
                            width="1"
                            height="1"
                        />
                    ) : null
                )
            )}
        </svg>
    );
}

function Arrow() {
    return <span aria-hidden>→</span>;
}

export default function MirrorLanding({
    sampleDatasetSlug,
}: {
    sampleDatasetSlug: string | null;
}) {
    const { status: sessionStatus } = useSession();
    const signedIn = sessionStatus === 'authenticated';
    const pageRef = useRef<HTMLDivElement>(null);
    const heroRef = useRef<HTMLCanvasElement>(null);
    const stageRef = useRef<HTMLCanvasElement>(null);
    const pinRef = useRef<HTMLElement>(null);
    const [step, setStep] = useState(0);
    const stepRef = useRef(0);
    stepRef.current = step;

    useEffect(() => {
        const hero = heroRef.current;
        const stage = stageRef.current;
        if (
            !hero ||
            !stage ||
            typeof window === 'undefined' ||
            !hero.getContext?.('2d')
        )
            return;
        const stopHero = startHeroMirror(hero);
        const stopStage = startResearchStage(stage, () => stepRef.current);
        return () => {
            stopHero();
            stopStage();
        };
    }, []);

    useEffect(() => {
        const page = pageRef.current;
        const pin = pinRef.current;
        if (!page || !pin) return;
        const onScroll = () => {
            const r = pin.getBoundingClientRect();
            const top = page.getBoundingClientRect().top;
            const run = r.height - page.clientHeight;
            if (run <= 0) return;
            const p = Math.max(0, Math.min(0.9999, -(r.top - top) / run));
            setStep(Math.floor(p * STEPS.length));
        };
        page.addEventListener('scroll', onScroll, { passive: true });
        window.addEventListener('resize', onScroll);
        onScroll();
        return () => {
            page.removeEventListener('scroll', onScroll);
            window.removeEventListener('resize', onScroll);
        };
    }, []);

    const jumpTo = useCallback((k: number) => {
        const page = pageRef.current;
        const pin = pinRef.current;
        if (!page || !pin) return;
        const top =
            pin.getBoundingClientRect().top -
            page.getBoundingClientRect().top +
            page.scrollTop;
        const run = pin.offsetHeight - page.clientHeight;
        const reduce = window.matchMedia?.(
            '(prefers-reduced-motion: reduce)'
        ).matches;
        page.scrollTo({
            top: top + (run * (k + 0.5)) / STEPS.length,
            behavior: reduce ? 'auto' : 'smooth',
        });
    }, []);

    const scene = SCENES[step];

    return (
        <div ref={pageRef} className={styles.page}>
            <div className={styles.navwrap}>
                <nav className={styles.nav} aria-label="Main">
                    <a className={styles.brand} href="#top">
                        Algorithmic Mirror
                    </a>
                    <div className={styles.links}>
                        <a href="#research">Research</a>
                        <a href="#how">How it works</a>
                        <a href="#download">Download your data</a>
                        <a href="#team">People</a>
                        {/* signed in: every Mirror wordmark leads here, so
                            the way back to the mirrors is on this page */}
                        <Link
                            href={signedIn ? '/app' : '/login'}
                            className={`${styles.pill} ${styles.navPill}`}
                        >
                            {signedIn ? 'Your mirrors' : 'Sign in'}
                        </Link>
                    </div>
                </nav>
            </div>

            <header className={styles.hero} id="top">
                <canvas ref={heroRef} className={styles.bg} aria-hidden />
                <div className={styles.heroIn}>
                    <h1 className={styles.h1}>
                        Algorithmic
                        <br />
                        Mirror
                    </h1>
                    <p className={styles.tag}>
                        Ever wonder what determines what you see on TikTok,
                        YouTube, or Netflix?
                    </p>
                    <p className={styles.lead}>
                        MIT Media Lab, Synthetic Society Lab and Oxford
                        Child-centred AI Lab are researching how algorithms
                        create hidden profiles of young people based on their
                        online activity. Built on Latent Lab, we&rsquo;ve
                        developed Algorithmic Mirror that reveals how platforms
                        might categorize our digital traces.
                    </p>
                    <div className={styles.ctas}>
                        <Link
                            href="/upload"
                            className={`${styles.pill} ${styles.solid}`}
                        >
                            Upload your data <Arrow />
                        </Link>
                        {sampleDatasetSlug && (
                            <Link
                                href={`/${sampleDatasetSlug}`}
                                className={styles.pill}
                            >
                                Explore a sample map
                            </Link>
                        )}
                        <a href="#download" className={styles.pill}>
                            How to get your data
                        </a>
                    </div>
                </div>
            </header>

            <main>
                <section
                    ref={pinRef}
                    className={styles.pin}
                    id="research"
                    aria-label="Research"
                >
                    <div className={styles.pinIn}>
                        <div className={styles.pinHead}>
                            <h2 className={styles.h2}>Research</h2>
                        </div>
                        <div className={styles.stage}>
                            <canvas ref={stageRef} aria-hidden />
                            <span className={styles.when}>{scene.when}</span>
                            <div className={styles.stCap}>
                                <span className={styles.cap}>{scene.note}</span>
                                <span className={styles.cap}>
                                    Map shown: a sample history
                                </span>
                            </div>
                        </div>
                        <div className={styles.panel}>
                            <div className={styles.ptop}>
                                <span className={styles.count}>
                                    {String(step + 1).padStart(2, '0')}
                                    <small> / {STEPS.length}</small>
                                </span>
                            </div>
                            <div className={styles.steps}>
                                {STEPS.map((s, i) => (
                                    <div
                                        key={i}
                                        className={`${styles.step}${i === step ? ` ${styles.on}` : ''}`}
                                        aria-hidden={i !== step}
                                    >
                                        {s.kind === 'text' && (
                                            <p className={styles.txt}>
                                                {s.text}
                                            </p>
                                        )}
                                        {s.kind === 'stat' && (
                                            <>
                                                <div className={styles.stat}>
                                                    <b>{s.n}</b>
                                                    <span>of 27</span>
                                                </div>
                                                <p className={styles.txt}>
                                                    {s.text}
                                                </p>
                                                <blockquote
                                                    className={styles.quote}
                                                >
                                                    <p>{s.quote}</p>
                                                    <span
                                                        className={styles.cap}
                                                    >
                                                        {s.who}
                                                    </span>
                                                </blockquote>
                                            </>
                                        )}
                                        {s.kind === 'paper' && (
                                            <div className={styles.paper}>
                                                <span className={styles.cap}>
                                                    CHI 2025 · Workshop on
                                                    Human-AI Interaction for
                                                    Augmented Reasoning
                                                </span>
                                                <b>
                                                    Algorithmic Mirror:
                                                    Designing an Interactive
                                                    Tool to Promote
                                                    Self-Reflection for YouTube
                                                    Recommendations
                                                </b>
                                                <span
                                                    className={styles.authors}
                                                >
                                                    Yui Kondo, Kevin Dunnell,
                                                    Qing Xiao, Jun Zhao, Luc
                                                    Rocher
                                                </span>
                                                <div>
                                                    <a
                                                        className={`${styles.pill} ${styles.paperLink}`}
                                                        href="https://arxiv.org/abs/2504.16615"
                                                        target="_blank"
                                                        rel="noopener noreferrer"
                                                        tabIndex={
                                                            i === step ? 0 : -1
                                                        }
                                                    >
                                                        Read on arXiv ·
                                                        2504.16615
                                                    </a>
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                ))}
                            </div>
                            <div
                                className={styles.prog}
                                role="group"
                                aria-label="Jump to a step"
                            >
                                {GROUP.map((g, k) => (
                                    <button
                                        key={k}
                                        type="button"
                                        aria-label={`Step ${k + 1}`}
                                        aria-current={
                                            k === step ? 'step' : undefined
                                        }
                                        className={`${k && GROUP[k - 1] !== g ? styles.g : ''}${k <= step ? ` ${styles.on}` : ''}`}
                                        onClick={() => jumpTo(k)}
                                    />
                                ))}
                            </div>
                        </div>
                    </div>
                </section>

                <div className={styles.main}>
                    <div className={styles.sh} id="how">
                        <h2 className={styles.h2}>How it works</h2>
                    </div>
                    <div className={styles.three}>
                        {HOW.map((h) => (
                            <div key={h.title} className={styles.hstep}>
                                <PixelIcon rows={h.icon} />
                                <b>{h.title}</b>
                                <p>{h.body}</p>
                            </div>
                        ))}
                    </div>

                    <div className={styles.sh} id="download">
                        <h2 className={styles.h2}>
                            How to download your data
                        </h2>
                        <span className={styles.cap}>
                            Steps checked {DOWNLOAD_CHECKED}
                        </span>
                    </div>
                    <p className={styles.dlLead}>
                        Every platform has to give you a copy of your own
                        data. Request it from each one, wait for the file,
                        then upload the one file named below.
                    </p>
                    <div className={styles.three}>
                        {PLATFORM_DOWNLOADS.map((d) => (
                            <article
                                key={d.key}
                                className={styles.dl}
                                aria-labelledby={`dl-${d.key}`}
                            >
                                <header className={styles.dlHead}>
                                    <i
                                        className={styles.dlDot}
                                        style={{
                                            background: `var(--am-${d.key})`,
                                        }}
                                        aria-hidden
                                    />
                                    <b id={`dl-${d.key}`}>{d.name}</b>
                                    <span className={styles.cap}>{d.wait}</span>
                                </header>
                                <a
                                    className={styles.dlStart}
                                    href={d.start.href}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                >
                                    {d.start.label} <Arrow />
                                </a>
                                <ol className={styles.dlSteps}>
                                    {d.steps.map((step) => (
                                        <li key={step}>{step}</li>
                                    ))}
                                </ol>
                                <div className={styles.dlFile}>
                                    <span className={styles.cap}>
                                        Upload this file
                                    </span>
                                    <code>{d.file}</code>
                                    <small>in {d.where}</small>
                                    {d.alt && <small>Also works: {d.alt}</small>}
                                </div>
                                {d.note && (
                                    <p className={styles.dlNote}>{d.note}</p>
                                )}
                            </article>
                        ))}
                    </div>
                    <ul className={styles.dlTips}>
                        {DOWNLOAD_TIPS.map((tip) => (
                            <li key={tip}>{tip}</li>
                        ))}
                    </ul>

                    <div className={styles.sh} id="more-data">
                        <h3 className={styles.h3}>More of your data</h3>
                        <span className={styles.cap}>
                            Not read by the mirror yet
                        </span>
                    </div>
                    <p className={styles.dlLead}>
                        Your watch history is one trace among many. These are
                        the others you can ask for, and the profiles platforms
                        have already written about you.
                    </p>
                    {(
                        Object.keys(OTHER_DOWNLOAD_GROUPS) as Array<
                            keyof typeof OTHER_DOWNLOAD_GROUPS
                        >
                    ).map((group) => (
                        <section
                            key={group}
                            className={styles.dlGroup}
                            aria-labelledby={`dl-group-${group}`}
                        >
                            <span
                                className={styles.cap}
                                id={`dl-group-${group}`}
                            >
                                {OTHER_DOWNLOAD_GROUPS[group]}
                            </span>
                            <div className={styles.three}>
                                {OTHER_DOWNLOADS.filter(
                                    (o) => o.group === group
                                ).map((o) => (
                                    <article
                                        key={o.name}
                                        className={styles.dlOther}
                                        aria-label={`${o.name} export`}
                                    >
                                        <header className={styles.dlHead}>
                                            <b>{o.name}</b>
                                            <span className={styles.cap}>
                                                {o.wait}
                                            </span>
                                        </header>
                                        {o.start.href ? (
                                            <a
                                                className={styles.dlStart}
                                                href={o.start.href}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                            >
                                                {o.start.label} <Arrow />
                                            </a>
                                        ) : (
                                            <span className={styles.dlStart}>
                                                {o.start.label}
                                            </span>
                                        )}
                                        <ol className={styles.dlSteps}>
                                            {o.steps.map((step) => (
                                                <li key={step}>{step}</li>
                                            ))}
                                        </ol>
                                        <div className={styles.dlFile}>
                                            <span className={styles.cap}>
                                                Keep
                                            </span>
                                            <code>{o.file}</code>
                                        </div>
                                        <p className={styles.dlNote}>
                                            {o.note}
                                        </p>
                                    </article>
                                ))}
                            </div>
                        </section>
                    ))}

                    <div className={styles.sh} id="team">
                        <h2 className={styles.h2}>People</h2>
                    </div>
                    <div className={styles.team}>
                        {PEOPLE.map((p) => (
                            <div key={p.slug} className={styles.person}>
                                <img
                                    className={styles.av}
                                    src={`/brand/mirror/people/${p.slug}.jpg`}
                                    alt={p.name}
                                    loading="lazy"
                                />
                                <b>{p.name}</b>
                                <span>{p.title}</span>
                            </div>
                        ))}
                    </div>

                    <div className={styles.final} id="privacy">
                        <p className={styles.privacy}>
                            <span className={styles.cap}>Privacy</span>
                            Your files build your mirror and nothing else. You
                            can delete your exports, and the mirror, at any time
                            from your home screen. This mirror shows what you
                            watched, not who you are.
                        </p>
                        <Link
                            href="/upload"
                            className={`${styles.pill} ${styles.solid}`}
                        >
                            Upload your data <Arrow />
                        </Link>
                    </div>

                    <footer className={styles.footer}>
                        <span className={styles.cap}>
                            Algorithmic Mirror · mirror.media.mit.edu
                        </span>
                        <p>{PLATFORM_DISCLAIMER}</p>
                        <p className={styles.credit}>
                            Typeface: Gridular by Mark Bloom, CoType Foundry,
                            used under{' '}
                            <a
                                href="https://creativecommons.org/licenses/by-nd/4.0/"
                                target="_blank"
                                rel="noopener noreferrer"
                            >
                                CC BY-ND 4.0
                            </a>
                            .
                        </p>
                    </footer>
                </div>
            </main>
        </div>
    );
}

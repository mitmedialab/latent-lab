'use client';

import ArrowOutwardIcon from '@mui/icons-material/ArrowOutward';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import PersonOutlineIcon from '@mui/icons-material/PersonOutline';
import SmartToyOutlinedIcon from '@mui/icons-material/SmartToyOutlined';
import Image from 'next/image';
import React, { useEffect, type ReactNode } from 'react';

import {
    ABOUT, CONTACT_EMAIL, HERO, INVESTIGATIONS, JOIN, LEARN, MAILTO, ORG, PARTNERS, PROJECT_PAGE, PUBLICATIONS, SOCIAL,
} from '@/lib/brand/platform/landing';
import AgentMcpPanel from './AgentMcpPanel';
import { LandingProvider, useLanding, type Audience, type LLTheme } from './AudienceContext';
import mediaLabLogo from './assets/media_lab_logo.png';
import viralCommLogo from './assets/viral_comm_logo.png';
import { EvolutionDemo, OverlayDemo, SynthesisDemo } from './demos/EngineDemos';
import DotLogo from './DotLogo';
import styles from './Landing.module.css';
import ScrollField from './ScrollField';
import './tokens.css';

/**
 * Latent Lab landing (ADR-074, platform brand) — the project's public
 * research landing: nav with the Human / Agent switch and theme toggle, hero
 * over the latent-landscape canvas, the For-agents MCP band, three
 * investigations with live engine views, About, the consortium partner strip,
 * Publications, Join the team with the contact card, Learn more, footer.
 *
 * Layout lives here; every string, link and member logo is data in
 * `@/lib/brand/platform/landing.ts`. Light/dark and the audience choice
 * persist per browser (AudienceContext); the theme tokens are scoped to
 * `.llRoot` (tokens.css) so they never touch the app shell.
 */

/* --- shared bits ---------------------------------------------------- */

const Wordmark: React.FC<{ size?: number }> = ({ size = 14 }) => (
    <div className={styles.wordmark}>
        <DotLogo size={size + 10} />
        <span style={{ fontSize: size }}>latent lab</span>
    </div>
);

const Caret: React.FC = () => <ChevronRightIcon fontSize="small" style={{ marginRight: -4 }} />;

const Dot: React.FC<{ color: string; glow?: boolean; opacity?: number }> = ({ color, glow = true, opacity }) => (
    <span className={styles.dot} style={{ background: color, boxShadow: glow ? `0 0 6px ${color}` : undefined, opacity }} />
);

/* --- audience toggle ------------------------------------------------ */

const AudienceToggle: React.FC = () => {
    const { audience, setAudience } = useLanding();
    const onKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
            e.preventDefault();
            setAudience('agent');
        } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
            e.preventDefault();
            setAudience('human');
        }
    };
    const option = (value: Audience, icon: ReactNode, label: string) => (
        <button
            type="button"
            role="tab"
            id={`audience-tab-${value}`}
            aria-selected={audience === value}
            aria-controls={`audience-panel-${value}`}
            tabIndex={audience === value ? 0 : -1}
            className={`${styles.audienceOption} ${audience === value ? styles.audienceOptionActive : ''}`}
            onClick={() => setAudience(value)}
        >
            {icon}
            <span>{label}</span>
        </button>
    );
    return (
        <div className={styles.audienceToggle} role="tablist" aria-label="Viewer mode: human or agent" onKeyDown={onKey}>
            <span className={`${styles.audienceThumb} ${audience === 'agent' ? styles.audienceThumbAgent : ''}`} aria-hidden="true" />
            {option('human', <PersonOutlineIcon fontSize="small" />, 'Human')}
            {option('agent', <SmartToyOutlinedIcon fontSize="small" />, 'Agent')}
        </div>
    );
};

const ThemeToggle: React.FC = () => {
    const { theme, setTheme } = useLanding();
    return (
        <div className={styles.themeToggle} role="group" aria-label="Theme">
            {(['light', 'dark'] as LLTheme[]).map((t) => (
                <button
                    key={t}
                    type="button"
                    onClick={() => setTheme(t)}
                    aria-pressed={theme === t}
                    className={`${styles.themeOption} ${theme === t ? styles.themeOptionActive : ''}`}
                >
                    {t}
                </button>
            ))}
        </div>
    );
};

/* --- nav ------------------------------------------------------------ */

const Nav: React.FC = () => {
    const { audience } = useLanding();
    const humanLinks: Array<[string, string]> = [
        ['Investigations', '#use-cases'],
        ['About', '#about'],
        ['Publications', '#publications'],
        ['Join the team', '#join'],
    ];
    const agentLinks: Array<[string, string]> = [
        ['MCP', '#mcp'],
        ['API discovery', '/api/'],
        ['OpenAPI', '/api/openapi.json'],
        ['Device login', '/device'],
    ];
    const links = audience === 'agent' ? agentLinks : humanLinks;
    return (
        <div className={styles.nav}>
            <Wordmark size={14} />
            <span className={styles.spacer} />
            <nav className={styles.navLinks} aria-label="Primary">
                {links.map(([label, href]) => (
                    <a key={label} href={href} className={styles.navLink}>{label}</a>
                ))}
            </nav>
            <span className={styles.navDivider} />
            <AudienceToggle />
            <a href={audience === 'agent' ? '/device' : MAILTO} className={styles.navCta}>
                {audience === 'agent' ? 'Get MCP key' : 'Contact us'} <Caret />
            </a>
            <ThemeToggle />
        </div>
    );
};

/* --- hero ----------------------------------------------------------- */

const HumanHero: React.FC = () => (
    <div id="audience-panel-human" role="tabpanel" aria-labelledby="audience-tab-human">
        <div className={styles.eyebrow}>
            <Dot color="var(--ll-ok)" />
            {ORG.eyebrow}
        </div>

        <h1 className={styles.heroH1}>
            {HERO.h1Line1}
            <br />
            {HERO.h1Line2Prefix}
            <span className={styles.gradientHeadline}>{HERO.h1Gradient}</span>
        </h1>

        <p className={styles.heroBody}>{HERO.lead}</p>

        <div className={styles.heroCtas}>
            <a href="/app" className={styles.btnPrimary}>
                Start exploring <Caret />
            </a>
            <a href="#use-cases" className={styles.btnGhost}>
                Watch demo
            </a>
            <span className={styles.heroVersion}>{HERO.version}</span>
        </div>

        <div className={styles.heroKpis}>
            <div className={styles.kpiCell}>
                <div className={styles.kpiLabel}>source agnostic</div>
                <div className={styles.kpiValue}>{HERO.sources.join(' · ')}</div>
            </div>
        </div>
    </div>
);

const Hero: React.FC = () => {
    const { audience, theme } = useLanding();
    return (
        <section className={styles.hero}>
            <div className={styles.heroField}>
                <ScrollField density={760} clusterCount={7} seed={71} theme={theme} />
            </div>
            <div className={styles.heroFieldMask} />
            <div className={styles.container}>
                {audience === 'human' ? <HumanHero /> : null}
                <AgentMcpPanel visible={audience === 'agent'} />
            </div>
        </section>
    );
};

/* --- investigation bands --------------------------------------------- */

const InvestigationBand: React.FC<{ n: string; title: string; body: string; visual: ReactNode; flip: boolean }> = ({
    n, title, body, visual, flip,
}) => (
    <section className={styles.band}>
        <div className={`${styles.container} ${styles.bandGrid} ${flip ? styles.bandGridFlip : ''}`}>
            <div className={styles.bandCopy}>
                <div className={styles.eyebrow}>
                    <Dot color="#a06bff" />
                    investigation · {n}
                </div>
                <h2 className={styles.bandH2}>{title}</h2>
                <p className={styles.bandBody}>{body}</p>
                <a href={MAILTO} className={styles.btnGhost}>
                    Explore investigations <Caret />
                </a>
            </div>
            <div className={styles.bandVisual}>{visual}</div>
        </div>
    </section>
);

/* --- about ---------------------------------------------------------- */

const About: React.FC = () => (
    <section id="about" className={styles.about}>
        <div className={styles.container}>
            <div className={styles.eyebrow}>
                <Dot color="var(--ll-ink)" glow={false} opacity={0.7} />
                About Latent Lab
            </div>
            <div className={styles.aboutGrid}>
                <h2 className={styles.bandH2}>{ABOUT.heading}</h2>
                <div>
                    {ABOUT.paragraphs.map((text) => (
                        <p key={text.slice(0, 24)} className={styles.aboutPara}>{text}</p>
                    ))}
                </div>
            </div>
        </div>
    </section>
);

/* --- partners ------------------------------------------------------- */

const Partners: React.FC = () => (
    <section className={styles.partners} aria-label="Partners and sponsors">
        <div className={styles.container}>
            <div className={styles.eyebrowPlain}>Partners &amp; sponsors</div>
            <div className={styles.partnersGrid}>
                {PARTNERS.map((logo) => (
                    <div key={logo.name} className={styles.partnerCell}>
                        <Image src={logo.src} alt={logo.name} />
                    </div>
                ))}
            </div>
        </div>
    </section>
);

/* --- publications --------------------------------------------------- */

const Publications: React.FC = () => (
    <section id="publications" className={styles.band}>
        <div className={styles.container}>
            <div className={styles.bandHeader}>
                <h2 className={styles.bandH2}>Publications</h2>
                <span className={styles.bandMonoMeta}>{String(PUBLICATIONS.length).padStart(2, '0')} · selected</span>
            </div>
            <div className={styles.pubList}>
                {PUBLICATIONS.map((p, i) => (
                    <a key={p.href} href={p.href} target="_blank" rel="noopener noreferrer" className={styles.pubRow}>
                        <span className={styles.pubIndex}>{String(i + 1).padStart(2, '0')}</span>
                        <span className={styles.pubTitle}>{p.title}</span>
                        <span className={styles.pubKind}>{p.kind}</span>
                        <span className={styles.pubMeta}>
                            {p.meta} <ArrowOutwardIcon fontSize="inherit" />
                        </span>
                    </a>
                ))}
            </div>
        </div>
    </section>
);

/* --- join ----------------------------------------------------------- */

const ContactCard: React.FC = () => {
    const rows: Array<[string, string, string]> = [
        ['email', CONTACT_EMAIL, MAILTO],
        ['x', SOCIAL.x.handle, SOCIAL.x.href],
        ['linkedin', SOCIAL.linkedin.handle, SOCIAL.linkedin.href],
        ['project', PROJECT_PAGE.label, PROJECT_PAGE.href],
    ];
    return (
        <div className={styles.contactCard}>
            <div className={styles.contactCardHead}>
                <div className={styles.contactCardId}>
                    <DotLogo size={22} />
                    <div>
                        <div className={styles.contactCardTitle}>Contact card</div>
                        <div className={styles.contactCardSub}>{ORG.contactSub}</div>
                    </div>
                </div>
                <span className={styles.contactCardStatus}>● online</span>
            </div>
            {rows.map(([k, v, href]) => (
                <a
                    key={k}
                    href={href}
                    target={href.startsWith('http') ? '_blank' : undefined}
                    rel="noopener noreferrer"
                    className={styles.contactRow}
                >
                    <span className={styles.contactRowKey}>{k}</span>
                    <span className={styles.contactRowValue}>{v}</span>
                    <span className={styles.contactRowMeta}>↗</span>
                </a>
            ))}
        </div>
    );
};

const Join: React.FC = () => {
    const { theme } = useLanding();
    return (
        <section id="join" className={styles.join}>
            <div className={styles.heroField} style={{ opacity: 0.4 }}>
                <ScrollField density={380} clusterCount={4} seed={313} showContours={false} intensity={0.7} theme={theme} />
            </div>
            <div className={styles.heroFieldMask} />
            <div className={`${styles.container} ${styles.joinGrid}`}>
                <div>
                    <div className={styles.eyebrow}>
                        <Dot color="#5dd58f" />
                        Join the team
                    </div>
                    <h2 className={styles.joinH2}>{JOIN.heading}</h2>
                    <p className={styles.joinBody}>{JOIN.body}</p>
                    <a href={MAILTO} className={styles.btnPrimary}>
                        Contact us <Caret />
                    </a>
                </div>
                <ContactCard />
            </div>
        </section>
    );
};

/* --- learn more ----------------------------------------------------- */

const LearnMore: React.FC = () => (
    <section id="learn" className={styles.band}>
        <div className={styles.container}>
            <div className={styles.bandHeader}>
                <h2 className={styles.bandH2}>Learn more.</h2>
                <span className={styles.bandMonoMeta}>{String(LEARN.length).padStart(2, '0')} · resources</span>
            </div>
            <div className={styles.learnGrid}>
                {LEARN.map((l) => (
                    <a key={l.href} href={l.href} target="_blank" rel="noopener noreferrer" className={styles.learnCard}>
                        <span className={styles.learnCardKind}>{l.kind}</span>
                        <span className={styles.learnCardTitle}>{l.title}</span>
                        <span className={styles.learnCardMeta}>
                            <span>{l.meta}</span>
                            <ArrowOutwardIcon fontSize="inherit" />
                        </span>
                    </a>
                ))}
            </div>
        </div>
    </section>
);

/* --- footer --------------------------------------------------------- */

const SiteFooter: React.FC = () => (
    <footer className={styles.footer}>
        <div className={styles.container}>
            <div className={styles.footerTop}>
                <Wordmark size={13} />
                <span className={styles.eyebrowPlain}>housed at</span>
                <a href={ORG.groupUrl} target="_blank" rel="noopener noreferrer">
                    <Image src={viralCommLogo} alt="Viral Communications" className={styles.footerLogo} style={{ height: 28, width: 'auto' }} />
                </a>
                <a href={ORG.mediaLabUrl} target="_blank" rel="noopener noreferrer">
                    <Image src={mediaLabLogo} alt="MIT Media Lab" className={styles.footerLogo} style={{ height: 22, width: 'auto' }} />
                </a>
                <span className={styles.spacer} />
                <a href={SOCIAL.x.href} target="_blank" rel="noopener noreferrer" className={styles.footerLink}>
                    X · {SOCIAL.x.handle}
                </a>
                <a href={SOCIAL.linkedin.href} target="_blank" rel="noopener noreferrer" className={styles.footerLink}>
                    LinkedIn
                </a>
                <a href={MAILTO} className={styles.footerLink}>{CONTACT_EMAIL}</a>
            </div>
            <div className={styles.footerBottom}>
                <span className={styles.eyebrowPlain}>© {new Date().getFullYear()} · Latent Lab</span>
                <span className={styles.spacer} />
                <a href="/api/" className={styles.footerMute}>For agents</a>
                <a href={PROJECT_PAGE.href} target="_blank" rel="noopener noreferrer" className={styles.footerMute}>
                    Project page
                </a>
            </div>
        </div>
    </footer>
);

/* --- root ----------------------------------------------------------- */

const LandingInner: React.FC = () => {
    const { theme, audience } = useLanding();

    useEffect(() => {
        // A machine-readable hint agents can scrape from the rendered HTML: a
        // <link rel="alternate"> to the discovery manifest, so headless
        // crawlers find the API even when they render "human" mode.
        if (typeof document === 'undefined') return;
        const existing = document.querySelector('link[data-ll-mcp="api"]') as HTMLLinkElement | null;
        const href = `${window.location.origin.replace(/\/$/, '')}/api/`;
        const link = existing || document.createElement('link');
        link.setAttribute('rel', 'alternate');
        link.setAttribute('type', 'application/json');
        link.setAttribute('title', 'Latent Lab API discovery (MCP)');
        link.setAttribute('href', href);
        link.setAttribute('data-ll-mcp', 'api');
        if (!existing) document.head.appendChild(link);
    }, []);

    return (
        <div className={`${styles.root} llRoot`} data-ll-theme={theme} data-ll-audience={audience}>
            <Nav />
            <Hero />
            <section id="use-cases">
                <InvestigationBand {...INVESTIGATIONS[0]} visual={<OverlayDemo />} flip={false} />
                <InvestigationBand {...INVESTIGATIONS[1]} visual={<EvolutionDemo />} flip />
                <InvestigationBand {...INVESTIGATIONS[2]} visual={<SynthesisDemo />} flip={false} />
            </section>
            <About />
            <Partners />
            <Publications />
            <Join />
            <LearnMore />
            <SiteFooter />
        </div>
    );
};

export default function PlatformLanding() {
    return (
        <LandingProvider>
            <LandingInner />
        </LandingProvider>
    );
}

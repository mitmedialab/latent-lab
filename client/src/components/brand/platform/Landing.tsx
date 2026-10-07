'use client';

import { useEffect, useState } from 'react';
import Image from 'next/image';

import Logo from '@/assets/ll_logo_black.png';
import mediaLabLogo from './assets/media_lab_logo.png';
import viralCommLogo from './assets/viral_comm_logo.png';
import {
    ABOUT,
    CONTACT_EMAIL,
    HERO_VIDEO,
    JOIN,
    ORG,
    PARTNERS,
    PUBLICATIONS,
    RESOURCES,
    SOCIAL,
    TAGLINE,
    USE_CASES,
} from '@/lib/brand/platform/landing';
import DeviceModal from './DeviceModal';
import styles from './Landing.module.css';

/**
 * Latent Lab landing (ADR-074, platform brand) — the project's research
 * landing page: hero over the timeline recording, three use cases with
 * product recordings, about, the consortium-member logo carousel,
 * publications, "Join the team" and the contact footer.
 *
 * Every piece of content is data in `@/lib/brand/platform/landing.ts`; this
 * file is layout. The recordings are MP4s under `public/brand/platform/`
 * (re-encoded from the original GIFs), so they play as muted, looping
 * `<video>`s with a poster frame.
 */

const MAILTO = `mailto:${CONTACT_EMAIL}`;

function openMail() {
    window.location.href = MAILTO;
}

/** A muted, looping product recording with its first frame as the poster. */
function Recording({ src, poster, alt }: { src: string; poster: string; alt: string }) {
    return (
        <video
            className={styles.images}
            src={src}
            poster={poster}
            autoPlay
            loop
            muted
            playsInline
            preload="metadata"
            aria-label={alt}
        />
    );
}

/* Social glyphs drawn inline (the originals were icon-set bitmaps). */
function MailIcon() {
    return (
        <svg viewBox="0 0 24 24" width="35" height="35" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
            <rect x="3" y="5" width="18" height="14" rx="2" />
            <path d="m3 7 9 6 9-6" />
        </svg>
    );
}

function XIcon() {
    return (
        <svg viewBox="0 0 24 24" width="35" height="35" fill="currentColor" aria-hidden="true">
            <path d="M17.5 3h3l-7.1 8.1L21.7 21h-6.3l-4.9-6.4L4.8 21h-3l7.6-8.7L1.5 3h6.4l4.4 5.9L17.5 3Zm-1.1 16.2h1.7L7.1 4.7H5.3l11.1 14.5Z" />
        </svg>
    );
}

function LinkedInIcon() {
    return (
        <svg viewBox="0 0 24 24" width="35" height="35" fill="currentColor" aria-hidden="true">
            <path d="M4.98 3.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5ZM3 9h4v12H3V9Zm7 0h3.8v1.7h.1c.5-1 1.8-2 3.8-2 4 0 4.8 2.6 4.8 6V21h-4v-5.5c0-1.3 0-3-1.9-3s-2.1 1.4-2.1 2.9V21h-4V9Z" />
        </svg>
    );
}

export default function PlatformLanding() {
    const [deviceModalOpen, setDeviceModalOpen] = useState(false);
    const [hamburgerOpen, setHamburgerOpen] = useState(false);

    const startExploring = () => {
        // Allow mobile landscape users through — only warn in portrait on small screens.
        const isPortrait = window.innerHeight > window.innerWidth;
        if (window.innerWidth <= 480 && isPortrait) {
            setDeviceModalOpen(true);
        } else {
            window.location.href = '/app';
        }
    };

    const toggleHamburger = () => setHamburgerOpen((open) => !open);

    // Close the hamburger when the window grows past the breakpoint.
    useEffect(() => {
        const onResize = () => {
            if (window.innerWidth > 768) setHamburgerOpen(false);
        };
        window.addEventListener('resize', onResize);
        return () => window.removeEventListener('resize', onResize);
    }, []);

    const navLinks = (
        <>
            <a href="#Use-Case" onClick={() => setHamburgerOpen(false)}>Use Cases</a>
            <a href="#Mission" onClick={() => setHamburgerOpen(false)}>About</a>
            <a href="#Publications" onClick={() => setHamburgerOpen(false)}>Publications</a>
            <a href="#Join-The-Team" onClick={() => setHamburgerOpen(false)}>Join The Team</a>
            <section className={styles.launch}>
                <button className={styles.launchButton} onClick={openMail}>
                    Contact Us
                </button>
            </section>
        </>
    );

    return (
        <div className={styles.landingPage}>
            <div className={styles.frontPage}>
                <video
                    className={styles.heroVideo}
                    src={HERO_VIDEO.src}
                    poster={HERO_VIDEO.poster}
                    autoPlay
                    loop
                    muted
                    playsInline
                    aria-hidden="true"
                />
                <header className={styles.header}>
                    <Image src={Logo} alt="Latent Lab logo" className={styles.logo} />
                    <h1 className={styles.title}>Latent Lab</h1>

                    <nav className={styles.navigation} aria-label="Sections">{navLinks}</nav>

                    <button
                        type="button"
                        className={styles.hamburger}
                        onClick={toggleHamburger}
                        aria-label="Menu"
                        aria-expanded={hamburgerOpen}
                    >
                        <div className={styles.burger} />
                        <div className={styles.burger} />
                        <div className={styles.burger} />
                    </button>

                    {hamburgerOpen && <nav className={styles.open}>{navLinks}</nav>}
                </header>

                <div className={styles.main}>
                    <h1>Latent Lab</h1>
                    <p>{TAGLINE}</p>
                    <button className={styles.mainButton} onClick={startExploring}>
                        <b>Start Exploring</b>
                    </button>
                    {deviceModalOpen && <DeviceModal onClose={() => setDeviceModalOpen(false)} />}
                </div>

            </div>

            <section className={styles.usecases}>
                <h2 id="Use-Case" />
                {USE_CASES.map((useCase, index) => {
                    const copy = (
                        <div className={styles.column} key="copy">
                            <h2>{useCase.title}</h2>
                            <p>{useCase.body}</p>
                            <a href={MAILTO}>
                                <button className={styles.exploreButton}>Explore Use Cases</button>
                            </a>
                        </div>
                    );
                    const media = (
                        <div className={styles.column} key="media">
                            <Recording src={useCase.video} poster={useCase.poster} alt={useCase.alt} />
                        </div>
                    );
                    // Alternate copy/media sides, as the original page did.
                    return (
                        <div className={styles.useBlocks} key={useCase.id}>
                            {index % 2 === 0 ? [copy, media] : [media, copy]}
                        </div>
                    );
                })}
            </section>

            <section className={styles.about}>
                <h2 id="Mission">About Latent Lab</h2>
                <p>{ABOUT}</p>
            </section>

            <section className={styles.partners} aria-label="Media Lab consortium members">
                <div className={styles.carousel}>
                    <div className={styles.carouselContent}>
                        {/* The strip is rendered twice so the scroll animation loops seamlessly. */}
                        {[0, 1].map((copy) =>
                            PARTNERS.map((logo) => (
                                <div key={`${copy}-${logo.name}`}>
                                    <Image
                                        src={logo.src}
                                        alt={copy === 0 ? `${logo.name} logo` : ''}
                                        className={styles.partnerLogo}
                                    />
                                </div>
                            )),
                        )}
                    </div>
                </div>
            </section>

            <section className={styles.publications}>
                <h2 id="Publications">Publications</h2>
                <div className={styles.pubContainer}>
                    {PUBLICATIONS.map((publication) => (
                        <div key={publication.href}>
                            <a
                                href={publication.href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className={styles.pubBox}
                            >
                                {publication.title}
                            </a>
                        </div>
                    ))}
                </div>
            </section>

            <section className={styles.join}>
                <h2 id="Join-The-Team">Join The Team</h2>
                <p>{JOIN}</p>
                <section className={styles.launch}>
                    <button className={styles.launchButton} onClick={openMail}>
                        Contact Us
                    </button>
                </section>
            </section>

            <footer className={styles.footer}>
                <section className={styles.footerSocialMedia}>
                    <a href={MAILTO} className={styles.smImage} aria-label="Email us">
                        <MailIcon />
                    </a>
                    <a
                        href={SOCIAL.x.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={styles.smImage}
                        aria-label="Latent Lab on X"
                    >
                        <XIcon />
                    </a>
                    <a
                        href={SOCIAL.linkedin.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={styles.smImage}
                        aria-label="Latent Lab on LinkedIn"
                    >
                        <LinkedInIcon />
                    </a>
                </section>
                <section className={styles.footerInfo}>
                    <section className={styles.footerLeft}>
                        <h3>Contact Us</h3>
                        <p>{ORG.name}</p>
                        <p>
                            Email through{' '}
                            <b>
                                <a href={MAILTO}>{CONTACT_EMAIL}</a>
                            </b>
                        </p>
                        <p>
                            Follow us on X{' '}
                            <b>
                                <a href={SOCIAL.x.href} target="_blank" rel="noopener noreferrer">
                                    {SOCIAL.x.handle}
                                </a>
                            </b>
                        </p>
                        <p>
                            Connect with us on{' '}
                            <b>
                                <a href={SOCIAL.linkedin.href} target="_blank" rel="noopener noreferrer">
                                    {SOCIAL.linkedin.label}
                                </a>
                            </b>
                        </p>
                    </section>
                    <section className={styles.footerRight}>
                        <h3>Learn More</h3>
                        {RESOURCES.map((resource) => (
                            <p key={resource.href}>
                                <a href={resource.href} target="_blank" rel="noopener noreferrer">
                                    {resource.title}
                                </a>
                            </p>
                        ))}
                    </section>
                </section>
                <section className={styles.footerBottom}>
                    <div className={styles.footerLogo}>
                        <p className={styles.copyright}>© {new Date().getFullYear()} Latent Lab</p>
                        <a href={ORG.groupUrl} target="_blank" rel="noopener noreferrer">
                            <Image
                                src={viralCommLogo}
                                alt="Viral Communications Group"
                                className={styles.viralLogoImg}
                            />
                        </a>
                        <a href={ORG.mediaLabUrl} target="_blank" rel="noopener noreferrer">
                            <Image src={mediaLabLogo} alt="MIT Media Lab" className={styles.mediaLabLogoImg} />
                        </a>
                    </div>
                </section>
            </footer>
        </div>
    );
}

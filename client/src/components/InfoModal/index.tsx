'use client';

import Link from 'next/link';
import { Fragment } from 'react';

import { useBrand } from '@/lib/brand/BrandProvider';
import type { BrandLink } from '@/lib/brand/registry';
import { MIRROR_ABOUT } from '@/lib/brand/mirror/about';
import { ABOUT_STORY } from '@/lib/brand/platform/about';
import styles from './InfoModal.module.css';
import TmdbAttribution from '@/components/brand/mirror/TmdbAttribution';

interface InfoModalProps {
    setInfoTriggerd: (infoTriggered: boolean) => void;
}

/** A name, linked when the brand data gives a page for it. */
function Person({ link }: { link: BrandLink }) {
    if (!link.href) return <>{link.name}</>;
    return (
        <Link className={styles.link} href={link.href} target="_blank">
            {link.name}
        </Link>
    );
}

/** "A", "A and B", "A, B, and C" — with each name linked where possible. */
function NameList({ people }: { people: BrandLink[] }) {
    return (
        <>
            {people.map((person, i) => {
                const isLast = i === people.length - 1;
                const isSecondLast = i === people.length - 2;
                return (
                    <Fragment key={person.name}>
                        <Person link={person} />
                        {!isLast && people.length > 2 && ', '}
                        {!isLast && people.length === 2 && ' '}
                        {isSecondLast && 'and '}
                    </Fragment>
                );
            })}
        </>
    );
}

/**
 * The platform's expanded about sheet: the research, the three
 * investigations, the engine, publications and where to learn more. Every
 * string is data in `lib/brand/platform/about.ts` (itself drawn from the
 * landing's copy), so the landing and this sheet say the same thing.
 */
function PlatformStory() {
    const story = ABOUT_STORY;
    return (
        <>
            <p className={styles.lead}>{story.lead}</p>
            {story.paragraphs.map((text) => (
                <p key={text}>{text}</p>
            ))}

            <h3 className={styles.sectionHeading}>{story.research.heading}</h3>
            {story.research.paragraphs.map((text) => (
                <p key={text}>{text}</p>
            ))}

            <ol className={styles.investigations}>
                {story.investigations.map((inv) => (
                    <li key={inv.n} className={styles.investigation}>
                        <span className={styles.investigationIndex}>{inv.n}</span>
                        <span className={styles.investigationBody}>
                            <span className={styles.investigationTitle}>{inv.title}</span>
                            <span className={styles.investigationText}>{inv.body}</span>
                        </span>
                    </li>
                ))}
            </ol>

            <h3 className={styles.sectionHeading}>{story.engine.heading}</h3>
            {story.engine.paragraphs.map((text) => (
                <p key={text}>{text}</p>
            ))}

            <h3 className={styles.sectionHeading}>Publications</h3>
            <ul className={styles.resources}>
                {story.publications.map((pub) => (
                    <li key={pub.href} className={styles.resource}>
                        <span className={styles.resourceKind}>{pub.kind}</span>
                        <Link
                            className={styles.resourceTitle}
                            href={pub.href}
                            target="_blank"
                        >
                            {pub.title}
                        </Link>
                        <span className={styles.resourceMeta}>{pub.meta}</span>
                    </li>
                ))}
            </ul>

            <h3 className={styles.sectionHeading}>Learn more</h3>
            <ul className={styles.resources}>
                {story.learn.map((item) => (
                    <li key={item.href} className={styles.resource}>
                        <span className={styles.resourceKind}>{item.kind}</span>
                        <Link
                            className={styles.resourceTitle}
                            href={item.href}
                            target="_blank"
                        >
                            {item.title}
                        </Link>
                        <span className={styles.resourceMeta}>{item.meta}</span>
                    </li>
                ))}
            </ul>
        </>
    );
}

/**
 * The Algorithmic Mirror about sheet, in the landing's voice: the serif
 * headline with its italic violet word, the lede, what it is, the five
 * processing stages, the three exports, the privacy line, and the notices
 * the data sources require. Every string is data in
 * `lib/brand/mirror/about.ts`, drawn from the landing and upload screens.
 */
function MirrorStory() {
    const story = MIRROR_ABOUT;
    return (
        <>
            <span className={`${styles.eyebrow} ${styles.mirrorEyebrow}`}>{story.eyebrow}</span>
            <h2 className={`${styles.heading} ${styles.mirrorHeading}`}>
                {story.heading.before}
                <em>{story.heading.em}</em>
                {story.heading.after}
            </h2>
            <p className={styles.lead}>{story.lead}</p>

            <h3 className={styles.sectionHeading}>{story.what.heading}</h3>
            {story.what.paragraphs.map((text) => (
                <p key={text}>{text}</p>
            ))}

            <h3 className={styles.sectionHeading}>{story.how.heading}</h3>
            <ol className={styles.stages}>
                {story.how.stages.map((stage) => (
                    <li key={stage.name}>
                        <strong>{stage.name}.</strong> {stage.body}
                    </li>
                ))}
            </ol>

            <h3 className={styles.sectionHeading}>{story.reads.heading}</h3>
            <ul className={styles.exports}>
                {story.reads.exports.map((entry) => (
                    <li key={entry.platform} className={styles.export}>
                        <span className={styles.exportPlatform}>{entry.platform}</span>
                        <span className={styles.exportFile}>{entry.file}</span>
                        <span className={styles.exportHow}>{entry.how}</span>
                        <span className={styles.exportWait}>{entry.wait}</span>
                    </li>
                ))}
            </ul>
            <p className={styles.exportsNote}>{story.reads.note}</p>

            <h3 className={styles.sectionHeading}>Privacy</h3>
            <p className={styles.privacyLead}>{story.privacy.heading}</p>
            {story.privacy.paragraphs.map((text) => (
                <p key={text}>{text}</p>
            ))}

            <h3 className={styles.sectionHeading}>Learn more</h3>
            <ul className={styles.resources}>
                {story.links.map((item) => (
                    <li key={item.href} className={styles.resource}>
                        <span className={styles.resourceKind}>{item.kind}</span>
                        <Link
                            className={styles.resourceTitle}
                            href={item.href}
                            target="_blank"
                        >
                            {item.title}
                        </Link>
                        <span className={styles.resourceMeta}>{item.meta}</span>
                    </li>
                ))}
            </ul>

            <p className={styles.notices}>
                <TmdbAttribution /> {story.disclaimer}
            </p>
        </>
    );
}

export default function InfoModal({ setInfoTriggerd }: InfoModalProps) {
    const { slug, displayName, about, tagline } = useBrand();
    const hasPeople = about.people.length > 0;
    const isPlatform = slug === 'platform';
    const isMirror = slug === 'mirror';
    const isFilescape = slug === 'filescape';

    return (
        <div className={styles.infoBackground} onClick={() => setInfoTriggerd(false)}>
            <div
                className={styles.infoModal}
                role="dialog"
                aria-label={`About ${displayName}`}
                onClick={(e) => e.stopPropagation()}
            >
                {isPlatform && (
                    <>
                        <span className={styles.eyebrow}>
                            <span className={styles.eyebrowDot} aria-hidden="true" />
                            {ABOUT_STORY.eyebrow}
                        </span>
                        <h2 className={styles.heading}>{ABOUT_STORY.heading}</h2>
                    </>
                )}
                {isMirror && <MirrorStory />}
                {/* filescape: the New Landscape sheet's head — the app
                    glyph, a centred title and the tagline. */}
                {isFilescape && (
                    <div className={styles.fsHead}>
                        <img
                            className={styles.fsIcon}
                            src="/brand/filescape/glyph.svg"
                            alt=""
                            width={44}
                            height={44}
                        />
                        <h2 className={styles.heading}>About {displayName}</h2>
                        <p className={styles.fsTagline}>{tagline}</p>
                    </div>
                )}
                {/* No sentence opens with the display name: filescape's is
                    lower-case and must not be capitalised. The Mirror sheet
                    above says all of this in its own words. */}
                {!isMirror && (
                <p>
                    {hasPeople ? (
                        <>
                            This is {displayName}, a project by{' '}
                            <NameList people={about.people} />
                            {' '}from the <Person link={about.org} />
                            {about.advisor && (
                                <>
                                    {' '}advised by <Person link={about.advisor} />
                                </>
                            )}
                            .
                        </>
                    ) : (
                        <>
                            This is {displayName}, a project of the{' '}
                            <Person link={about.org} />.
                        </>
                    )}
                    {about.builtOnEngine &&
                        ' It is built on the Latent Lab engine.'}
                </p>
                )}
                {isPlatform && <PlatformStory />}
                {!isMirror && about.projectUrl && (
                    <p>
                        For more information, see the{' '}
                        <Link
                            className={styles.link}
                            target="_blank"
                            href={about.projectUrl}
                        >
                            official project page.
                        </Link>
                    </p>
                )}
                {!isMirror && (
                <p>
                    {isFilescape
                        ? 'To map a folder of your own, choose New landscape on the home screen. Files stay where they are.'
                        : 'To use this with your own data, click upload on the home page!'}
                </p>
                )}
                <div
                    onClick={() => setInfoTriggerd(false)}
                    className={styles.close}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') setInfoTriggerd(false);
                    }}
                >
                    Close
                </div>
            </div>
        </div>
    );
}

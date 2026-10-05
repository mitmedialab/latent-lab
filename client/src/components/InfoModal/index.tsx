'use client';

import Link from 'next/link';
import { Fragment } from 'react';

import { useBrand } from '@/lib/brand/BrandProvider';
import type { BrandLink } from '@/lib/brand/registry';
import styles from './InfoModal.module.css';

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

export default function InfoModal({ setInfoTriggerd }: InfoModalProps) {
    const { displayName, about } = useBrand();
    const hasPeople = about.people.length > 0;

    return (
        <div className={styles.infoBackground}>
            <div className={styles.infoModal}>
                {/* No sentence opens with the display name: filescape's is
                    lower-case and must not be capitalised. */}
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
                {about.projectUrl && (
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
                <p>
                    To use this with your own data, click upload on the home
                    page!
                </p>
                <div
                    onClick={() => setInfoTriggerd(false)}
                    className={styles.close}
                >
                    Close
                </div>
            </div>
        </div>
    );
}

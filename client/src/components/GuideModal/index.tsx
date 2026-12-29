'use client';

import { useEffect, useRef, useState } from 'react';

import { useBrand } from '@/lib/brand/BrandProvider';
import { getGuide, type GuideSection, type GuideTab } from '@/lib/brand/guide';
import styles from './GuideModal.module.css';
import TmdbAttribution from '@/components/brand/mirror/TmdbAttribution';

export type { GuideTab };

interface GuideModalProps {
    onClose: () => void;
    /**
     * Whether to offer the Uploading tab. Off for tenant-provisioned users,
     * whose identity and uploads belong to the embedding partner's app
     * (ADR-053).
     */
    showUploading?: boolean;
    /** Which tab opens first. */
    initialTab?: GuideTab;
}

function Section({ section }: { section: GuideSection }) {
    return (
        <>
            <h3 className={styles.sectionTitle}>{section.title}</h3>
            {(Array.isArray(section.intro) ? section.intro : [section.intro]).map((para) => (
                <p key={para} className={styles.intro}>
                    {para}
                </p>
            ))}
            <ul className={styles.tips}>
                {section.tips.map((tip) => (
                    <li key={tip.title} className={styles.tip}>
                        <strong className={styles.tipTitle}>{tip.title}</strong>{' '}
                        <span>{tip.body}</span>
                    </li>
                ))}
            </ul>
            {section.outro && <p className={styles.outro}>{section.outro}</p>}
            {section.links && section.links.length > 0 && (
                <ul className={styles.links}>
                    {section.links.map((link) => (
                        <li key={link.href}>
                            <a
                                href={link.href}
                                {...(/^https?:/.test(link.href)
                                    ? { target: '_blank', rel: 'noopener noreferrer' }
                                    : {})}
                            >
                                {link.title}
                            </a>
                            <span>{link.meta}</span>
                        </li>
                    ))}
                </ul>
            )}
        </>
    );
}

/**
 * The guide (opened by the "?" in the home screen's header and in the
 * map's timeline bar): two tabs, Viewing — what the map is and how to
 * explore it — and Uploading — how to bring your own data and what the
 * deployment does with it. Copy comes from `lib/brand/guide.ts` per brand;
 * the look from the brand's block in the CSS module, so the same component
 * reads as Latent Lab, Algorithmic Mirror or filescape.
 */
export default function GuideModal({
    onClose,
    showUploading = true,
    initialTab,
}: GuideModalProps) {
    const brand = useBrand();
    const guide = getGuide(brand);
    const closeRef = useRef<HTMLButtonElement>(null);
    const order: GuideTab[] = (
        guide.order ?? (['viewing', 'uploading', 'about'] as GuideTab[])
    ).filter(
        (id) =>
            (id !== 'uploading' || showUploading) &&
            (id !== 'about' || !!guide.about),
    );
    const [tab, setTab] = useState<GuideTab>(
        initialTab && order.includes(initialTab) ? initialTab : order[0],
    );

    useEffect(() => {
        // preventScroll: focusing the close button must not scroll a tall
        // dialog to its bottom before the heading has been read.
        closeRef.current?.focus({ preventScroll: true });
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [onClose]);

    const sectionFor = (id: GuideTab): GuideSection =>
        id === 'uploading'
            ? guide.uploading
            : id === 'about' && guide.about
              ? guide.about
              : guide.viewing;
    const tabs = order.map((id) => ({ id, label: sectionFor(id).label }));
    const section = sectionFor(tab);

    return (
        <div
            className={styles.backdrop}
            onClick={onClose}
            data-testid="guide-backdrop"
        >
            <div
                className={styles.modal}
                role="dialog"
                aria-modal="true"
                aria-labelledby="guide-title"
                onClick={(event) => event.stopPropagation()}
            >
                <div className={styles.eyebrow}>
                    <span className={styles.eyebrowDot} aria-hidden="true" />
                    Guide
                </div>
                <h2 id="guide-title" className={styles.title}>
                    {guide.title}
                </h2>

                {tabs.length > 1 && (
                    <div className={styles.tabs} role="tablist" aria-label="Guide sections">
                        {tabs.map((t) => (
                            <button
                                key={t.id}
                                type="button"
                                role="tab"
                                id={`guide-tab-${t.id}`}
                                aria-selected={tab === t.id}
                                aria-controls="guide-panel"
                                className={`${styles.tab} ${tab === t.id ? styles.tabActive : ''}`}
                                onClick={() => setTab(t.id)}
                            >
                                {t.label}
                            </button>
                        ))}
                    </div>
                )}

                <div
                    id="guide-panel"
                    role="tabpanel"
                    aria-labelledby={`guide-tab-${tab}`}
                    className={styles.panel}
                >
                    <Section section={section} />
                </div>

                {guide.attribution === 'tmdb' && (
                    <p className={styles.footnote}>
                        <TmdbAttribution />
                    </p>
                )}
                {guide.footnote && <p className={styles.footnote}>{guide.footnote}</p>}

                <button
                    ref={closeRef}
                    type="button"
                    className={styles.close}
                    onClick={onClose}
                >
                    {guide.closeLabel}
                </button>
            </div>
        </div>
    );
}

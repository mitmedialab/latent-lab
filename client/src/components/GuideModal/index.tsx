'use client';

import { useEffect, useRef, useState } from 'react';

import { useBrand } from '@/lib/brand/BrandProvider';
import { getGuide, type GuideSection } from '@/lib/brand/guide';
import styles from './GuideModal.module.css';

export type GuideTab = 'viewing' | 'uploading';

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
            <p className={styles.intro}>{section.intro}</p>
            <ul className={styles.tips}>
                {section.tips.map((tip) => (
                    <li key={tip.title} className={styles.tip}>
                        <strong className={styles.tipTitle}>{tip.title}</strong>{' '}
                        <span>{tip.body}</span>
                    </li>
                ))}
            </ul>
            {section.outro && <p className={styles.outro}>{section.outro}</p>}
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
    initialTab = 'viewing',
}: GuideModalProps) {
    const brand = useBrand();
    const guide = getGuide(brand);
    const closeRef = useRef<HTMLButtonElement>(null);
    const [tab, setTab] = useState<GuideTab>(
        showUploading ? initialTab : 'viewing',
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

    const tabs: Array<{ id: GuideTab; label: string }> = [
        { id: 'viewing', label: guide.viewing.label },
        ...(showUploading ? [{ id: 'uploading' as const, label: guide.uploading.label }] : []),
    ];
    const section = tab === 'uploading' ? guide.uploading : guide.viewing;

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

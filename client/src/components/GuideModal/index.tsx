'use client';

import { useEffect, useRef, useState } from 'react';

import { useBrand } from '@/lib/brand/BrandProvider';
import { getGuide } from '@/lib/brand/guide';
import styles from './GuideModal.module.css';

interface GuideModalProps {
    onClose: () => void;
    /**
     * Whether to show the "load your own data" paragraph. Off for
     * tenant-provisioned users, whose identity and uploads belong to the
     * embedding partner's app (ADR-053).
     */
    showOwnDataNote?: boolean;
}

/**
 * The homescreen guide (opened by the GuideButton on the left of /app):
 * what the map is, how to explore it, how to bring your own data, and the
 * deployment's demo recording. Copy and the recording's path come from
 * `lib/brand/guide.ts` per brand; the look comes from the brand's block in
 * the CSS module, so the same component reads as Latent Lab, Algorithmic
 * Mirror or filescape.
 */
export default function GuideModal({ onClose, showOwnDataNote = true }: GuideModalProps) {
    const brand = useBrand();
    const guide = getGuide(brand);
    const closeRef = useRef<HTMLButtonElement>(null);
    // The recording is a static asset a deployment may ship without; the
    // <video> error (a 404) swaps in the placeholder instead of a broken
    // player.
    const [demoMissing, setDemoMissing] = useState(false);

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
                <div className={styles.eyebrow}>Guide</div>
                <h2 id="guide-title" className={styles.title}>
                    {guide.title}
                </h2>
                <p className={styles.intro}>{guide.intro}</p>

                <div className={styles.body}>
                    <ul className={styles.tips}>
                        {guide.tips.map((tip) => (
                            <li key={tip.title} className={styles.tip}>
                                <strong className={styles.tipTitle}>{tip.title}</strong>{' '}
                                <span>{tip.body}</span>
                            </li>
                        ))}
                    </ul>

                    <figure className={styles.demo}>
                        {demoMissing ? (
                            <div className={styles.demoMissing} role="note">
                                {guide.demo.unavailable}
                            </div>
                        ) : (
                            <video
                                className={styles.demoVideo}
                                src={guide.demo.src}
                                poster={guide.demo.poster}
                                controls
                                muted
                                playsInline
                                preload="metadata"
                                aria-label={guide.demo.caption}
                                onError={() => setDemoMissing(true)}
                            />
                        )}
                        <figcaption className={styles.demoCaption}>{guide.demo.caption}</figcaption>
                    </figure>
                </div>

                {showOwnDataNote && <p className={styles.ownData}>{guide.ownData}</p>}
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

import Link from 'next/link';

import { ACTIVE_BRAND } from '@/lib/brand/registry';
import styles from './Landing.module.css';

/**
 * Platform landing (ADR-074) — the root page of a `platform` build.
 *
 * Deliberately neutral: the product name, its tagline and a way into the
 * app. A deployment that wants a marketing page puts its own in front.
 */
export default function PlatformLanding() {
    return (
        <div className={styles.page}>
            <main className={styles.hero}>
                <h1 className={styles.title}>{ACTIVE_BRAND.displayName}</h1>
                <p className={styles.tagline}>{ACTIVE_BRAND.tagline}</p>
                <Link href="/app" className={styles.cta}>
                    Open the app
                </Link>
            </main>
        </div>
    );
}

'use client';

import styles from '@/components/Loading/Loading.module.css';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

export default function Loading() {
    return (
        <div className={styles.initLoading}>
            <div className={styles.loadingContainer}>
                <h1 className={styles.header}>{ACTIVE_BRAND.displayName}</h1>
                {ACTIVE_BRAND.slug === 'filescape'
                    ? ACTIVE_BRAND.tagline
                    : 'Knowledge exploration powered by artificial intelligence'}
                <div className={styles.loading}>
                    {ACTIVE_BRAND.slug === 'filescape' ? 'Loading landscape...' : 'Loading dataset...'}
                    <div className={styles.spinner}></div>
                </div>
            </div>
        </div>
    );
}

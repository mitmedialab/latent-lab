import React, { useEffect } from 'react';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import styles from './Loading.module.css';

// Algorithmic Mirror (ADR-074): the handoff's heading voice — serif with one
// italic violet word — over the brand's own tagline. Every other brand keeps
// the platform's wordmark and line exactly as they were.
const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';
const [BRAND_FIRST_WORD, ...BRAND_REST_WORDS] = ACTIVE_BRAND.displayName.split(' ');

interface LoadingProps {
    loaded: boolean;
    setLoadingModalOpen: (val: boolean) => void;
}

const Loading = ({ loaded, setLoadingModalOpen }: LoadingProps) => {
    // Loading State store
    const { loadingMessage } = useLoadingStateStore();

    // Automatically close the modal when loaded becomes true
    useEffect(() => {
        if (loaded) {
            setLoadingModalOpen(false);
        }
    }, [loaded, setLoadingModalOpen]);

    return (
        <div className={styles.initLoading}>
            <div className={styles.loadingContainer}>
                <h1 className={`${styles.header}${IS_MIRROR ? ' am-serif' : ''}`}>
                    {IS_MIRROR && BRAND_REST_WORDS.length > 0 ? (
                        <>
                            {BRAND_FIRST_WORD} <em>{BRAND_REST_WORDS.join(' ')}</em>
                        </>
                    ) : (
                        ACTIVE_BRAND.displayName
                    )}
                </h1>
                {IS_MIRROR
                    ? ACTIVE_BRAND.tagline
                    : 'Knowledge exploration powered by artificial intelligence'}
                {loaded ? (
                    <div className={styles.loading}>Loading complete!</div>
                ) : (
                    <div className={styles.loading}>
                        {loadingMessage}
                        <div className={styles.spinner}></div>
                    </div>
                )}
            </div>
        </div>
    );
};

export default Loading;

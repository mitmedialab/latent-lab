'use client';

import { useEffect } from 'react';
import styles from '@/components/Loading/Loading.module.css';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

interface ErrorProps {
    error: Error & { digest?: string };
    reset: () => void;
}

export default function Error({ error, reset }: ErrorProps) {
    useEffect(() => {
        // Log the error to an error reporting service
        console.error('Dataset page error:', error);
    }, [error]);

    const getErrorMessage = () => {
        if (error.message.includes('Unauthorized')) {
            return "You don't have permission to access this dataset. Please log in or request access.";
        }
        if (
            error.message.includes('not found') ||
            error.message.includes('404')
        ) {
            return 'Dataset not found. Please check the URL or browse available datasets.';
        }
        return 'Something went wrong loading this dataset. Please try again.';
    };

    return (
        <div className={styles.initLoading}>
            <div className={styles.loadingContainer}>
                <h1 className={styles.header}>{ACTIVE_BRAND.displayName}</h1>
                <div style={{ textAlign: 'center', marginBottom: '24px' }}>
                    {getErrorMessage()}
                </div>
                <div style={{ display: 'flex', gap: '16px' }}>
                    <button className={styles.go} onClick={reset}>
                        Try Again
                    </button>
                    <button
                        className={styles.go}
                        onClick={() => (window.location.href = '/app')}
                    >
                        Go Home
                    </button>
                </div>
            </div>
        </div>
    );
}

'use client';

import React from 'react';
import { usePathname } from 'next/navigation';
import styles from './PortraitOverlay.module.css';
import { useIsMobile } from '@/hooks/useIsMobile';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

const NON_DATASET_ROUTES = new Set([
    '/',
    '/account',
    '/login',
    '/upload',
    '/upload-progress',
    '/csv-preview',
    '/files-preview',
    '/graph',
    '/device',
    '/embed',
]);

function shouldShowOverlay(pathname: string | null): boolean {
    if (!pathname) return false;
    if (pathname === '/app' || pathname.startsWith('/app/')) return true;
    // /[dataset] is a single-segment dynamic route at the root; treat any
    // single-segment path that isn't a known static route as a dataset slug.
    if (NON_DATASET_ROUTES.has(pathname)) return false;
    return /^\/[^/]+$/.test(pathname);
}

export default function PortraitOverlay() {
    const { isMobile, isPortrait } = useIsMobile();
    const pathname = usePathname();

    if (!isMobile || !isPortrait) return null;
    if (!shouldShowOverlay(pathname)) return null;

    return (
        <div className={styles.overlay}>
            <div className={styles.content}>
                <div className={styles.phoneIcon}>
                    <svg
                        width="64"
                        height="64"
                        viewBox="0 0 64 64"
                        fill="none"
                        xmlns="http://www.w3.org/2000/svg"
                    >
                        <rect
                            x="18"
                            y="8"
                            width="28"
                            height="48"
                            rx="4"
                            stroke="white"
                            strokeWidth="2.5"
                            fill="none"
                        />
                        <circle cx="32" cy="50" r="2" fill="white" />
                        <path
                            d="M50 20 L56 26 L50 32"
                            stroke="white"
                            strokeWidth="2.5"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            fill="none"
                            className={styles.arrow}
                        />
                    </svg>
                </div>
                <h2 className={styles.title}>Rotate Your Device</h2>
                <p className={styles.message}>
                    Please turn your device sideways for the best experience
                    with {ACTIVE_BRAND.displayName}.
                </p>
            </div>
        </div>
    );
}

'use client';

import React from 'react';
import styles from './MobilePanelOverlay.module.css';
import { useIsMobile } from '@/hooks/useIsMobile';

interface MobilePanelOverlayProps {
    isOpen: boolean;
    onClose: () => void;
    children: React.ReactNode;
}

/**
 * On mobile landscape, wraps panel content in a slide-over overlay
 * with a backdrop. On desktop, renders children directly (pass-through).
 */
export default function MobilePanelOverlay({
    isOpen,
    onClose,
    children,
}: MobilePanelOverlayProps) {
    const { isMobileLandscape } = useIsMobile();

    if (!isMobileLandscape) {
        return <>{children}</>;
    }

    if (!isOpen) return null;

    return (
        <>
            <div className={styles.backdrop} onClick={onClose} />
            <div className={styles.panel}>{children}</div>
        </>
    );
}

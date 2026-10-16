'use client';

import { FaCircleQuestion } from 'react-icons/fa6';

import styles from './GuideModal.module.css';

interface GuideButtonProps {
    onClick: () => void;
    disabled?: boolean;
}

/**
 * The tab on the left edge of the homescreen that opens the GuideModal.
 * Fixed to the viewport at mid-height, flush with the page's left padding
 * so it never covers a tile; the label runs vertically along the edge.
 */
export default function GuideButton({ onClick, disabled = false }: GuideButtonProps) {
    return (
        <button
            type="button"
            className={styles.guideTab}
            onClick={onClick}
            disabled={disabled}
            title="How to use this map"
            aria-label="Open the guide"
            aria-haspopup="dialog"
        >
            <FaCircleQuestion className={styles.guideTabIcon} aria-hidden="true" />
            <span className={styles.guideTabLabel}>Guide</span>
        </button>
    );
}

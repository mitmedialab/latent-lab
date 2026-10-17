'use client';

import { FaCircleQuestion } from 'react-icons/fa6';

import styles from './GuideModal.module.css';

interface GuideButtonProps {
    onClick: () => void;
    disabled?: boolean;
    /** Extra class from the host (the home header's action cluster). */
    className?: string;
}

/**
 * The "?" icon button that opens the GuideModal. On the home screen it sits
 * in the header's action cluster at the right, beside the AI Settings gear,
 * and takes the gear's look (muted, ink on hover) per brand.
 */
export default function GuideButton({ onClick, disabled = false, className }: GuideButtonProps) {
    return (
        <button
            type="button"
            className={`${styles.guideButton} ${className ?? ''}`}
            onClick={onClick}
            disabled={disabled}
            title="Guide: viewing and uploading"
            aria-label="Open the guide"
            aria-haspopup="dialog"
        >
            <FaCircleQuestion aria-hidden="true" />
        </button>
    );
}

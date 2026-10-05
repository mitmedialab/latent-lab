import React, { ReactNode } from 'react';
import Tooltip from '@mui/material/Tooltip';
import { FaCircleInfo } from 'react-icons/fa6';
import styles from './ToolbarPanel.module.css';

interface ToolbarPanelProps {
    isOpen: boolean;
    title: string;
    icon: ReactNode;
    children: ReactNode;
    description?: string;
    className?: string;
}

const ToolbarPanel = ({
    isOpen,
    title,
    icon,
    children,
    description,
    className = '',
}: ToolbarPanelProps) => {
    return (
        <div
            className={`${styles.panelContainer} ${
                isOpen ? styles.panelOpen : styles.panelClosed
            } ${className}`}
        >
            <div className={styles.headingContainer}>
                <div className={styles.headingIcon}>{icon}</div>
                {title}
                <Tooltip
                    title={description || ''}
                    placement="bottom"
                    arrow
                >
                    <div className={styles.infoIcon}>
                        <FaCircleInfo />
                    </div>
                </Tooltip>
            </div>
            <div className={styles.divisor}></div>
            {children}
        </div>
    );
};

export default ToolbarPanel;

// Re-export styles for use in child components
export { styles as toolbarPanelStyles };

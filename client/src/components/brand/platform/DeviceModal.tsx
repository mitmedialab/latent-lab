'use client';

import styles from './DeviceModal.module.css';

/**
 * Shown when "Start Exploring" is pressed on a small portrait screen: the map
 * wants a landscape viewport. "Continue Anyway" still opens the app.
 */
export default function DeviceModal({ onClose }: { onClose: () => void }) {
    return (
        <div className={styles.infoBackground} role="dialog" aria-modal="true">
            <div className={styles.infoModal}>
                <button onClick={onClose} className={styles.close} aria-label="Close">
                    &times;
                </button>
                <p>
                    For the best experience, please rotate your device to landscape orientation
                    or use a larger screen.
                </p>
                <div className={styles.buttonContainer}>
                    <button
                        className={styles.mainButton}
                        onClick={() => {
                            onClose();
                            window.location.href = '/app';
                        }}
                    >
                        <b>Continue Anyway</b>
                    </button>
                </div>
            </div>
        </div>
    );
}

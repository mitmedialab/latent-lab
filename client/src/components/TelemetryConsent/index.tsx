import React from 'react';
import { ConsentTier } from '@/hooks/useKioskTelemetry';
import styles from './TelemetryConsent.module.css';

interface TelemetryConsentProps {
    onChoose: (tier: ConsentTier) => void;
}

const TelemetryConsent = ({ onChoose }: TelemetryConsentProps) => {
    return (
        <div className={styles.overlay} role="dialog" aria-modal="true">
            <div className={styles.panel}>
                <h2 className={styles.title}>Help improve this interface</h2>
                <p className={styles.body}>
                    This session can record how the interface is used. With
                    your permission we&apos;ll record what you do in this
                    session so we can understand how the interface supports
                    your work.
                </p>
                <p className={styles.body}>
                    No data leaves your computer until you choose an option
                    below. You can pick the option that matches how
                    comfortable you are sharing.
                </p>
                <div className={styles.options}>
                    <button
                        className={styles.optionButton}
                        onClick={() => onChoose('counts')}
                    >
                        <strong>Anonymous usage counts</strong>
                        <span>
                            Timestamps and event names only (e.g. &ldquo;asked a
                            question&rdquo;, &ldquo;opened a panel&rdquo;).
                            Recommended.
                        </span>
                    </button>
                    <button
                        className={styles.optionButton}
                        onClick={() => onChoose('counts_text')}
                    >
                        <strong>Counts plus the questions you ask</strong>
                        <span>
                            Same as above, but also the text of your questions
                            and the answers shown back. Helps us understand
                            what kinds of questions the interface supports.
                        </span>
                    </button>
                    <button
                        className={styles.optionMuted}
                        onClick={() => onChoose('none')}
                    >
                        <strong>No telemetry</strong>
                        <span>
                            Continue without sending any usage data.
                            Nothing else about the session changes.
                        </span>
                    </button>
                </div>
                <p className={styles.footnote}>
                    You can close this tab at any time to end the session.
                </p>
            </div>
        </div>
    );
};

export default TelemetryConsent;

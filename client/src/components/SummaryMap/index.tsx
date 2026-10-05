import React, { useState, useEffect, useRef, useMemo } from 'react';
import { FaChevronDown, FaChevronUp } from 'react-icons/fa6';
import styles from './SummaryMap.module.css';
import { generateSummary } from './utils';
import Dataset from '@/types/Dataset';
import FormattedData from '../Visualization/types/FormattedData';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useKioskLockdown } from '@/hooks/useKioskLockdown';

interface SummaryMapProps {
    dataInView: FormattedData[];
    dataset: Dataset;
}

const SUMMARY_TOP = 70; // Matches CSS top position

const SummaryMap = ({ dataInView, dataset }: SummaryMapProps) => {
    const { isMobileLandscape } = useIsMobile();
    const [collapsed, setCollapsed] = useState(true);
    const { searchType } = useSearchQAStore();
    const { autoSummarization } = useVisualizationConfigStore();
    const { setSummaryHeight } = useUIPanelStore();
    const kioskLocked = useKioskLockdown();

    // Track summary height for SelectionPanel positioning
    const summaryRef = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const el = summaryRef.current;
        if (!el) return;
        const observer = new ResizeObserver(() => {
            if (el) setSummaryHeight(el.offsetHeight);
        });
        observer.observe(el);
        return () => observer.disconnect();
    }, [setSummaryHeight]);
    const [fullText, setFullText] = useState(''); // The complete summary text
    const [displayedText, setDisplayedText] = useState(''); // Text being typed out
    const [isGenerating, setIsGenerating] = useState(false);
    const [isTyping, setIsTyping] = useState(false);

    // Track the current data for manual summarization
    const currentDataRef = useRef<FormattedData[]>([]);
    currentDataRef.current = dataInView;

    // Typing animation ref
    const typingIntervalRef = useRef<NodeJS.Timeout | null>(null);

    // Debounce timer ref
    const debounceTimerRef = useRef<NodeJS.Timeout | null>(null);

    // Track previous data IDs to detect meaningful changes
    const previousDataIdsRef = useRef<string>('');

    // Create a stable string of data IDs to compare changes
    const dataIdsSignature = useMemo(() => {
        if (dataInView.length === 0) return '';
        // Sort IDs to make comparison stable regardless of order
        const ids = dataInView.map(d => d.id).sort((a, b) => a - b);
        return ids.join(',');
    }, [dataInView]);

    // Compute directly instead of state to avoid re-render triggers
    const hasDataToSummarize = dataInView.length > 0;

    // Typewriter effect
    useEffect(() => {
        if (fullText && fullText !== displayedText) {
            setIsTyping(true);
            let currentIndex = 0;

            // Clear any existing interval
            if (typingIntervalRef.current) {
                clearInterval(typingIntervalRef.current);
            }

            // Reset displayed text
            setDisplayedText('');

            typingIntervalRef.current = setInterval(() => {
                if (currentIndex < fullText.length) {
                    setDisplayedText(fullText.slice(0, currentIndex + 1));
                    currentIndex++;
                } else {
                    if (typingIntervalRef.current) {
                        clearInterval(typingIntervalRef.current);
                    }
                    setIsTyping(false);
                }
            }, 15); // Speed: 15ms per character

            return () => {
                if (typingIntervalRef.current) {
                    clearInterval(typingIntervalRef.current);
                }
            };
        }
    }, [fullText]);

    // Auto-summarization effect with debouncing
    // Only triggers when the actual data IDs change, not on every render
    useEffect(() => {
        // Skip if auto-summarization is disabled or no data
        if (!autoSummarization || !hasDataToSummarize) {
            return;
        }

        // Skip if already generating
        if (isGenerating) {
            return;
        }

        // Skip if the data hasn't actually changed (same IDs)
        if (dataIdsSignature === previousDataIdsRef.current) {
            return;
        }

        // Update the ref immediately to prevent re-triggering during debounce wait
        previousDataIdsRef.current = dataIdsSignature;

        // Clear any pending debounce timer
        if (debounceTimerRef.current) {
            clearTimeout(debounceTimerRef.current);
        }

        // Debounce: wait 3 seconds after the last change before generating
        // This prevents constant regeneration during pan/zoom
        debounceTimerRef.current = setTimeout(() => {
            // Double-check conditions are still valid
            if (!autoSummarization || currentDataRef.current.length === 0) {
                return;
            }

            setIsGenerating(true);
            setDisplayedText('');
            setFullText('');

            generateSummary(currentDataRef.current, dataset).then((summary) => {
                setFullText(summary);
                setIsGenerating(false);
            }).catch((err) => {
                console.error('Summary generation failed:', err);
                setIsGenerating(false);
            });
        }, 3000); // 3 second debounce

        return () => {
            if (debounceTimerRef.current) {
                clearTimeout(debounceTimerRef.current);
            }
        };
    }, [dataIdsSignature, dataset, autoSummarization, hasDataToSummarize]);

    // Manual summarization handler
    const handleManualSummarize = () => {
        if (currentDataRef.current.length > 0) {
            setIsGenerating(true);
            setDisplayedText('');
            setFullText('');
            generateSummary(currentDataRef.current, dataset).then((summary) => {
                setFullText(summary);
                setIsGenerating(false);
            }).catch((err) => {
                console.error('Summary generation failed:', err);
                setIsGenerating(false);
            });
        }
    };

    // Clear everything immediately when switching to manual mode
    useEffect(() => {
        if (!autoSummarization) {
            // Clear all state immediately
            if (typingIntervalRef.current) {
                clearInterval(typingIntervalRef.current);
            }
            if (debounceTimerRef.current) {
                clearTimeout(debounceTimerRef.current);
            }
            setFullText('');
            setDisplayedText('');
            setIsGenerating(false);
            setIsTyping(false);
            // Reset the previous data IDs so next enable will regenerate
            previousDataIdsRef.current = '';
        }
    }, [autoSummarization]);

    // Cleanup on unmount
    useEffect(() => {
        return () => {
            if (typingIntervalRef.current) {
                clearInterval(typingIntervalRef.current);
            }
            if (debounceTimerRef.current) {
                clearTimeout(debounceTimerRef.current);
            }
        };
    }, []);

    // Don't render the box at all when in manual mode with no content and not generating
    if (!autoSummarization && !displayedText && !isGenerating) {
        return (
            <div ref={summaryRef} className={styles.manualButtonOnly}>
                <button
                    className={styles.summarizeButton}
                    onClick={handleManualSummarize}
                    disabled={!hasDataToSummarize || kioskLocked}
                    title={hasDataToSummarize ? 'Summarize current view' : 'No data to summarize'}
                >
                    Summarize View
                </button>
            </div>
        );
    }

    return (
        <>
            <div ref={summaryRef} className={styles.summaryText}>
                {isMobileLandscape && (
                    <div
                        className={styles.collapsibleHeader}
                        onClick={() => setCollapsed(!collapsed)}
                    >
                        <span className={styles.collapsibleTitle}>Summary</span>
                        <span className={styles.collapseIcon}>
                            {collapsed ? <FaChevronDown size={8} /> : <FaChevronUp size={8} />}
                        </span>
                    </div>
                )}
                {(!isMobileLandscape || !collapsed) && (
                <div>
                    {isGenerating ? (
                        <div className={styles.instructions}>
                            <div className={styles.generatingContainer}>
                                <span>Generating summary</span>
                                <span className={styles.typingDots}></span>
                            </div>
                        </div>
                    ) : !autoSummarization && displayedText ? (
                        // Manual mode with output
                        <div className={styles.manualModeContainer}>
                            <div className={styles.output}>
                                <div className={styles.outputInside}>
                                    {displayedText}
                                    {isTyping && <span className={styles.cursor}>|</span>}
                                </div>
                            </div>
                            <button
                                className={styles.summarizeButton}
                                onClick={handleManualSummarize}
                                disabled={!hasDataToSummarize || isTyping || kioskLocked}
                            >
                                Summarize View
                            </button>
                        </div>
                    ) : (
                        // Auto mode
                        <div className={styles.output}>
                            <div className={styles.outputInside}>
                                {displayedText}
                                {isTyping && <span className={styles.cursor}>|</span>}
                            </div>
                        </div>
                    )}
                </div>
                )}
            </div>
        </>
    );
};

export default SummaryMap;

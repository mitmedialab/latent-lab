'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import styles from './TimelineFieldModal.module.css';

import { useIsDatasetOwner } from '@/hooks/useIsDatasetOwner';
import api from '@/lib/api';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import {
    buildTimelineFieldOptions,
    formatTimelineValue,
    MetadataFieldLike,
    TimelineFieldOption,
} from '@/utils/timeline';

interface TimelineFieldModalProps {
    dataset?: Dataset;
    // Field list from `GET /dataset/slug/{slug}/metadata`.
    metadata?: MetadataFieldLike[];
    // True while that list is still being fetched: the field rows are not
    // known yet, so neither "no eligible field" nor "field unavailable"
    // can be asserted, and resetting a persisted field would act on false
    // information.
    metadataLoading?: boolean;
    // Loaded points; read from the visualization data store when omitted.
    dataPoints?: Data[];
    onClose: () => void;
}

const TITLE_ID = 'timeline-field-modal-title';
const DESCRIPTION_ID = 'timeline-field-modal-description';

const OWNER_NOTE =
    'Saved to this dataset — everyone who opens it will see this field on the timeline.';
const SESSION_NOTE =
    'Applies to this session only. The dataset owner can save it for everyone.';
const NO_ELIGIBLE_NOTE =
    'No metadata field in this dataset is eligible for the timeline. A field needs at least two distinct dates, years, or numbers.';
const LOADING_NOTE = 'Loading fields…';

const formatCount = (n: number) => n.toLocaleString('en-US');

// "n of N items": n = points that receive a timeline position, N = the
// dataset's item count as far as the client knows (the loaded points, or
// the field's own non-empty count when nothing is loaded yet / a metadata
// column is wider than the streamed-in points).
const coverageLabel = (option: TimelineFieldOption, itemCount: number) => {
    const total = Math.max(option.total, itemCount);
    // An `approx` option was classified from the summary's value sample;
    // its counts are estimates until the field's values are loaded.
    return `${option.approx ? '≈ ' : ''}${formatCount(option.count)} of ${formatCount(total)} items`;
};

const rangeLabel = (option: TimelineFieldOption) => {
    if (option.min === undefined || option.max === undefined) return '';
    const mode = option.mode ?? 'date';
    return `${option.approx ? '≈ ' : ''}${formatTimelineValue(option.min, mode, option.kind)} – ${formatTimelineValue(option.max, mode, option.kind)}`;
};

/**
 * Picker for the metadata field that drives the timeline slider
 * (ADR-075). Selecting a row applies immediately to the store; when the
 * viewer owns the dataset the choice is also persisted through
 * `PATCH /dataset/{id}/settings` so every future viewer opens the dataset
 * on that field. Non-owners (signed in or anonymous) get a session-only
 * switch.
 */
export default function TimelineFieldModal({
    dataset,
    metadata,
    metadataLoading = false,
    dataPoints,
    onClose,
}: TimelineFieldModalProps) {
    const storeDataPoints = useVisualizationDataStore((s) => s.dataPoints);
    const points = dataPoints ?? storeDataPoints;

    const timelineField = useTimelineStore((s) => s.timelineField);
    const { isOwner } = useIsDatasetOwner(dataset);

    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const mountedRef = useRef(true);
    const panelRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
        };
    }, []);

    // Move focus into the dialog so Escape / arrow navigation work without
    // a click, and so screen readers announce the title. Hand focus back to
    // whatever opened the dialog (the bottom-bar button) when it closes.
    useEffect(() => {
        const previouslyFocused =
            typeof document !== 'undefined'
                ? (document.activeElement as HTMLElement | null)
                : null;
        panelRef.current?.focus();
        return () => {
            if (
                previouslyFocused &&
                typeof previouslyFocused.focus === 'function'
            ) {
                previouslyFocused.focus();
            }
        };
    }, []);

    useEffect(() => {
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === 'Escape') {
                event.stopPropagation();
                onClose();
            }
        };
        document.addEventListener('keydown', handleKeyDown);
        return () => document.removeEventListener('keydown', handleKeyDown);
    }, [onClose]);

    const options = useMemo(
        () => buildTimelineFieldOptions(metadata, points),
        [metadata, points]
    );

    const activeOption = useMemo(
        () => options.find((option) => option.name === timelineField),
        [options, timelineField]
    );
    // A persisted field that no longer exists (dropped after a reprocess)
    // or is no longer eligible: the slider silently runs on the built-in
    // date path, so say so instead of showing nothing selected.
    const fallbackNote = useMemo(() => {
        if (timelineField === null) return null;
        if (!activeOption) {
            return `“${timelineField}” is unavailable in this dataset's metadata — using Date.`;
        }
        if (!activeOption.eligible) {
            return `“${timelineField}” is not eligible (${activeOption.reason}) — using Date.`;
        }
        return null;
    }, [activeOption, timelineField]);

    const anyEligibleField = options.some(
        (option) => !option.builtin && option.eligible
    );

    const applySelection = useCallback(
        async (name: string | null) => {
            setError(null);
            // Session-level switch first so the map responds immediately,
            // whether or not the persistence call below succeeds.
            useTimelineStore.getState().setTimelineField(name, 'user');
            if (!isOwner || !dataset) return;
            setSaving(true);
            try {
                await api.patch(`/dataset/${dataset.id}/settings`, {
                    timeline_field: name,
                });
            } catch (err) {
                if (!mountedRef.current) return;
                const message =
                    err instanceof Error && err.message
                        ? err.message
                        : 'Unknown error';
                setError(
                    `Could not save this choice to the dataset (${message}). It still applies to this session.`
                );
            } finally {
                if (mountedRef.current) setSaving(false);
            }
        },
        [dataset, isOwner]
    );

    const handleBackdropClick = (event: React.MouseEvent<HTMLDivElement>) => {
        if (event.target === event.currentTarget) onClose();
    };

    const itemCount = points.length;

    const content = (
        <div
            className={styles.backdrop}
            onClick={handleBackdropClick}
            data-testid="timeline-field-backdrop"
        >
            <div
                ref={panelRef}
                className={styles.panel}
                role="dialog"
                aria-modal="true"
                aria-labelledby={TITLE_ID}
                aria-describedby={DESCRIPTION_ID}
                tabIndex={-1}
            >
                <div className={styles.header}>
                    <h2 id={TITLE_ID} className={styles.title}>
                        Timeline field
                    </h2>
                    <button
                        type="button"
                        className={styles.closeButton}
                        onClick={onClose}
                        aria-label="Close"
                    >
                        ×
                    </button>
                </div>
                <p id={DESCRIPTION_ID} className={styles.description}>
                    Choose which field positions items on the timeline slider.
                </p>

                {!metadataLoading && fallbackNote && (
                    <div className={styles.note} role="status">
                        {fallbackNote}
                    </div>
                )}
                {!metadataLoading && !anyEligibleField && (
                    <div className={styles.note}>{NO_ELIGIBLE_NOTE}</div>
                )}

                <div
                    className={styles.list}
                    role="radiogroup"
                    aria-labelledby={TITLE_ID}
                    aria-busy={metadataLoading || undefined}
                >
                    {options.map((option, index) => {
                        const active = option.name === timelineField;
                        const labelId = `timeline-field-option-${index}-label`;
                        const metaId = `timeline-field-option-${index}-meta`;
                        const disabled = !option.eligible || saving;
                        return (
                            <button
                                key={option.name ?? '__builtin__'}
                                type="button"
                                role="radio"
                                aria-checked={active}
                                aria-labelledby={labelId}
                                aria-describedby={metaId}
                                disabled={disabled}
                                className={`${styles.option} ${
                                    active ? styles.optionActive : ''
                                } ${!option.eligible ? styles.optionDisabled : ''}`}
                                onClick={() => {
                                    if (!active) applySelection(option.name);
                                }}
                            >
                                <span
                                    className={`${styles.radio} ${
                                        active ? styles.radioActive : ''
                                    }`}
                                    aria-hidden="true"
                                />
                                <span className={styles.optionBody}>
                                    <span className={styles.optionHead}>
                                        <span
                                            id={labelId}
                                            className={styles.optionLabel}
                                            title={option.label}
                                        >
                                            {option.label}
                                        </span>
                                        {option.eligible && option.kind && (
                                            <span className={styles.badge}>
                                                {option.kind}
                                            </span>
                                        )}
                                    </span>
                                    <span
                                        id={metaId}
                                        className={
                                            option.eligible
                                                ? styles.optionMeta
                                                : styles.optionReason
                                        }
                                    >
                                        {option.eligible ? (
                                            <>
                                                <span
                                                    className={
                                                        styles.optionRange
                                                    }
                                                >
                                                    {rangeLabel(option)}
                                                </span>
                                                <span
                                                    className={
                                                        styles.optionCoverage
                                                    }
                                                >
                                                    {coverageLabel(
                                                        option,
                                                        itemCount
                                                    )}
                                                </span>
                                            </>
                                        ) : (
                                            <>
                                                not eligible —{' '}
                                                {option.reason ?? 'unavailable'}
                                            </>
                                        )}
                                    </span>
                                </span>
                            </button>
                        );
                    })}
                    {metadataLoading && (
                        <div className={styles.optionReason} role="status">
                            {LOADING_NOTE}
                        </div>
                    )}
                </div>

                <div className={styles.footer}>
                    <div className={styles.status} aria-live="polite">
                        {error ? (
                            <span className={styles.error}>{error}</span>
                        ) : saving ? (
                            <span className={styles.saving}>Saving…</span>
                        ) : (
                            <span className={styles.hint}>
                                {isOwner ? OWNER_NOTE : SESSION_NOTE}
                            </span>
                        )}
                    </div>
                    <div className={styles.actions}>
                        {timelineField !== null && (
                            <button
                                type="button"
                                className={styles.secondaryButton}
                                onClick={() => applySelection(null)}
                                disabled={saving || metadataLoading}
                            >
                                Reset to Date
                            </button>
                        )}
                        <button
                            type="button"
                            className={styles.primaryButton}
                            onClick={onClose}
                        >
                            Done
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );

    if (typeof document === 'undefined') return content;
    return createPortal(content, document.body);
}

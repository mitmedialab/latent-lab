import React, { useEffect, useMemo, useState } from 'react';
import {
    FaPlay,
    FaInfoCircle,
    FaPause,
    FaChevronDown,
    FaChevronUp,
    FaCalendarAlt,
} from 'react-icons/fa';

import InfoModal from '../InfoModal';
import RangeSlider from '../shared/RangeSlider';
import TimelineFieldModal from '../TimelineFieldModal';

import styles from './BottomNav.module.css';

import { AutoplayScale } from '@/types/AutoplayScale';
import Range from '@/types/Range';
import Dataset from '@/types/Dataset';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { resolveTimelineFieldByName,
    isTimelineFieldPending } from '@/utils/timeline';

interface BottomNavProps {
    maxRange: Range | undefined;
    // ADR-075: dataset record (owner check + persisted timeline_field) and
    // the metadata field list for the timeline field picker.
    dataset?: Dataset;
    metadata?: any[];
    // True while `/metadata` is still being fetched client-side, so the
    // picker can say "loading" instead of "no eligible field".
    metadataLoading?: boolean;
}

const BottomNav = ({
    maxRange,
    dataset,
    metadata,
    metadataLoading,
}: BottomNavProps) => {
    // UI Panel store
    const {
        timeNavOpen,
        setTimeNavOpen,
        settingsSelected,
        qaSelected,
        tableHeight,
        listViewSelected,
        workbenchOpen,
        comparativeDatasetPanelOpen,
        metadataFiltersPanelOpen,
        projectionTransformPanelOpen,
    } = useUIPanelStore();

    // Timeline store
    const {
        timelineRange,
        setTimelineRange,
        startAutoplay,
        stopAutoplay,
        autoplayTriggered,
        setAutoplayTriggered,
        autoplayScale,
        setAutoplayScale,
        timelineMode,
        timelineField,
        timelineFieldData,
        timelineStep,
        timelineAutoplayStep,
    } = useTimelineStore();
    const isIdMode = timelineMode === 'id';
    // ADR-075: a numeric metadata field drives the slider — no time units.
    const isNumericMode = timelineMode === 'numeric';
    const [infoTriggered, setInfoTriggerd] = useState(false);
    const [fieldPickerOpen, setFieldPickerOpen] = useState(false);

    // The Year/Month/… dropdown only makes sense in date mode; close it if
    // the mode changes underneath it (e.g. the viewer picks a numeric
    // field while it is open).
    useEffect(() => {
        if ((isIdMode || isNumericMode) && timeNavOpen) {
            setTimeNavOpen(false);
        }
    }, [isIdMode, isNumericMode, timeNavOpen, setTimeNavOpen]);

    const getAutoplayScale = (scale: AutoplayScale) => {
        switch (scale) {
            case AutoplayScale.Year:
                return 31557600000;
            case AutoplayScale.Month:
                return 2629800000;
            case AutoplayScale.Week:
                return 604800000;
            case AutoplayScale.Day:
                return 86400000;
            case AutoplayScale.Hour:
                return 3600000;
            case AutoplayScale.Minute:
                return 60000;
            // case AutoplayScale.Second:
            //   return 1000;
        }
    };

    const toggleAutoplay = () => {
        if (maxRange === undefined) return;
        if (autoplayTriggered) {
            stopAutoplay();
            setAutoplayTriggered(false);
        } else {
            // In id mode there's no time-unit dropdown, so step one row at
            // a time. The slider's own min/max already span the dataset's
            // id range, so 1-step autoplay scrubs through every row.
            // Numeric mode advances by the field's own per-tick step
            // (1 for integer columns, 1% of the span otherwise).
            const step = isIdMode
                ? 1
                : isNumericMode
                  ? timelineAutoplayStep
                  : getAutoplayScale(autoplayScale);
            startAutoplay(500, step, maxRange);
            setAutoplayTriggered(true);
        }
    };

    const handleSelectTimeUnit = (unit: AutoplayScale) => {
        setAutoplayScale(unit);
        setTimeNavOpen(false);
    };

    const translateSelectedTimeUnit = () => {
        switch (autoplayScale) {
            case AutoplayScale.Year:
                return 'Year';
            case AutoplayScale.Month:
                return 'Month';
            case AutoplayScale.Week:
                return 'Week';
            case AutoplayScale.Day:
                return 'Day';
            case AutoplayScale.Hour:
                return 'Hour';
            case AutoplayScale.Minute:
                return 'Minute';
        }
    };

    // The trigger reflects the field that actually drives the slider. A
    // persisted name that does not resolve against this dataset's metadata
    // (column dropped after a reprocess, or no longer eligible) leaves the
    // slider on the built-in date, and the button must say so rather than
    // light up. While the field list is still loading the name is taken at
    // face value. Same resolution the picker uses for its own note.
    // A field whose values are still being fetched (lazy metadata) is
    // taken at face value too, exactly like the list itself loading.
    const fieldResolved = useMemo(
        () =>
            timelineField === null ||
            !!metadataLoading ||
            isTimelineFieldPending(metadata, timelineField) ||
            resolveTimelineFieldByName(metadata, timelineField) !== null,
        [metadata, metadataLoading, timelineField]
    );
    const customFieldActive = timelineField !== null && fieldResolved;
    const activeFieldLabel = customFieldActive
        ? timelineField
        : timelineField
          ? `${timelineField} (unavailable — using Date)`
          : 'Date';
    // In numeric mode the unit slot names the field instead of a time unit.
    const numericSlotLabel = timelineField ?? 'Value';

    return (
        <>
            <div
                className={`${styles.BottomNavContainer} ${
                    workbenchOpen || settingsSelected || qaSelected || comparativeDatasetPanelOpen || metadataFiltersPanelOpen || projectionTransformPanelOpen
                        ? styles.collapsed
                        : styles.expanded
                }`}
                style={{ bottom: listViewSelected ? tableHeight : 0 }}
            >
                <div className={`${styles.wrapper}`}>
                    <button
                        type="button"
                        className={`${styles.fieldButton} ${
                            customFieldActive ? styles.fieldButtonActive : ''
                        }`}
                        onClick={() => setFieldPickerOpen(true)}
                        aria-label="Choose timeline field"
                        aria-haspopup="dialog"
                        title={`Timeline: ${activeFieldLabel}`}
                    >
                        <FaCalendarAlt />
                        {customFieldActive && (
                            <span
                                className={styles.fieldButtonDot}
                                aria-hidden="true"
                            />
                        )}
                    </button>

                    {isIdMode ? (
                        <div className={styles.timeSelectButton}>Row</div>
                    ) : isNumericMode ? (
                        <div
                            className={`${styles.timeSelectButton} ${styles.fieldNameSlot}`}
                            title={numericSlotLabel}
                        >
                            {numericSlotLabel}
                        </div>
                    ) : (
                        <div
                            className={styles.timeSelectButton}
                            onClick={() => setTimeNavOpen(!timeNavOpen)}
                        >
                            {translateSelectedTimeUnit()}{' '}
                            {timeNavOpen ? (
                                <FaChevronDown
                                    style={{ paddingLeft: 4, marginBottom: -2 }}
                                />
                            ) : (
                                <FaChevronUp
                                    style={{ paddingLeft: 4, marginBottom: -2 }}
                                />
                            )}
                        </div>
                    )}

                    <div className={styles.itemFull}>
                        {maxRange && (
                            <RangeSlider
                                min={maxRange.min}
                                max={maxRange.max}
                                value={timelineRange}
                                onChange={setTimelineRange}
                                step={isNumericMode ? timelineStep : 1}
                                labelScale={autoplayScale ?? AutoplayScale.Year}
                                mode={timelineMode}
                                // A resolved custom field pins its values
                                // to UTC; the built-in date path is local.
                                utc={timelineFieldData != null}
                            />
                        )}
                    </div>
                    {maxRange && (
                        <div className={styles.item}>
                            <button
                                onClick={() => {
                                    toggleAutoplay();
                                }}
                                className={styles.navButton}
                                aria-label={autoplayTriggered ? 'Pause timeline' : 'Play timeline'}
                            >
                                {autoplayTriggered ? <FaPause /> : <FaPlay />}
                            </button>
                        </div>
                    )}
                    <div className={styles.item}>
                        <button
                            onClick={() => setInfoTriggerd(true)}
                            className={styles.navButton}
                            aria-label="About this map"
                        >
                            <FaInfoCircle />
                        </button>
                    </div>
                </div>
                {infoTriggered && (
                    <InfoModal setInfoTriggerd={setInfoTriggerd} />
                )}
                {fieldPickerOpen && (
                    <TimelineFieldModal
                        dataset={dataset}
                        metadata={metadata}
                        metadataLoading={metadataLoading}
                        onClose={() => setFieldPickerOpen(false)}
                    />
                )}
                <div
                    className={`${styles.timesBox} ${
                        timeNavOpen
                            ? styles.timesBoxOpen
                            : styles.timesBoxClosed
                    }  ${workbenchOpen || settingsSelected || qaSelected || comparativeDatasetPanelOpen || metadataFiltersPanelOpen || projectionTransformPanelOpen ? styles.timesBoxShifted : ''}`}
                >
                    {timeNavOpen && !isIdMode && !isNumericMode && (
                        <>
                            <div
                                className={styles.timeButton}
                                onClick={() =>
                                    handleSelectTimeUnit(AutoplayScale.Year)
                                }
                            >
                                Year
                            </div>
                            <div
                                className={styles.timeButton}
                                onClick={() =>
                                    handleSelectTimeUnit(AutoplayScale.Month)
                                }
                            >
                                Month
                            </div>
                            <div
                                className={styles.timeButton}
                                onClick={() =>
                                    handleSelectTimeUnit(AutoplayScale.Day)
                                }
                            >
                                Day
                            </div>
                            <div
                                className={styles.timeButton}
                                onClick={() =>
                                    handleSelectTimeUnit(AutoplayScale.Hour)
                                }
                            >
                                Hour
                            </div>
                            <div
                                className={styles.timeButton}
                                onClick={() =>
                                    handleSelectTimeUnit(AutoplayScale.Minute)
                                }
                            >
                                Minute
                            </div>
                        </>
                    )}
                </div>
            </div>
        </>
    );
};

export default BottomNav;

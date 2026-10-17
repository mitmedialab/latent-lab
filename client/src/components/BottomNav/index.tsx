import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
    FaPlay,
    FaInfoCircle,
    FaPause,
    FaChevronDown,
    FaChevronUp,
    FaCalendarAlt,
} from 'react-icons/fa';

import { FaCircleQuestion } from 'react-icons/fa6';

import GuideModal from '../GuideModal';
import InfoModal from '../InfoModal';
import RangeSlider from '../shared/RangeSlider';
import WindowSlider from '../shared/WindowSlider';
import TimelineFieldModal from '../TimelineFieldModal';

import styles from './BottomNav.module.css';

import { AutoplayScale } from '@/types/AutoplayScale';
import Range from '@/types/Range';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useTenantSession } from '@/hooks/useTenantSession';
import { useTimelineStore } from '@/stores/useTimelineStore';
import {
    countPerWindow,
    getWindowStarts,
    resolveTimelineFieldByName,
    isTimelineFieldPending,
    TimelineWindow,
} from '@/utils/timeline';

const WINDOW_OPTIONS: { value: TimelineWindow; label: string }[] = [
    { value: 'free', label: 'Range' },
    { value: 'week', label: 'Week' },
    { value: 'month', label: 'Month' },
];

interface BottomNavProps {
    maxRange: Range | undefined;
    // ADR-075: dataset record (owner check + persisted timeline_field) and
    // the metadata field list for the timeline field picker.
    dataset?: Dataset;
    metadata?: any[];
    // True while `/metadata` is still being fetched client-side, so the
    // picker can say "loading" instead of "no eligible field".
    metadataLoading?: boolean;
    // Loaded points (throttled while streaming): week / month windows draw
    // a per-window item histogram from them and skip empty windows.
    dataPoints?: Data[];
}

const BottomNav = ({
    maxRange,
    dataset,
    metadata,
    metadataLoading,
    dataPoints,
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
        minMaxYears,
        windowSize,
        setWindowSize,
        setWindowAt,
        timelineValueMap,
    } = useTimelineStore();
    const isIdMode = timelineMode === 'id';
    // ADR-075: a numeric metadata field drives the slider — no time units.
    const isNumericMode = timelineMode === 'numeric';
    // Fixed-width week / month windows (date mode only): one thumb that
    // steps whole calendar windows instead of a free two-thumb range.
    const isWindowMode = windowSize !== 'free' && timelineMode === 'date';
    const windowUtc = timelineFieldData != null;
    const windowExtent = minMaxYears ?? maxRange;
    const windowStarts = useMemo(
        () =>
            isWindowMode && windowExtent
                ? getWindowStarts(windowExtent, windowSize, windowUtc)
                : [],
        [isWindowMode, windowExtent, windowSize, windowUtc]
    );
    // Keyed on the window list and the (throttled) points, never on the
    // slider position, so scrubbing doesn't recount.
    const windowCounts = useMemo(
        () =>
            dataPoints && windowStarts.length > 0
                ? countPerWindow(dataPoints, windowStarts, timelineValueMap)
                : undefined,
        [dataPoints, windowStarts, timelineValueMap]
    );
    // The unit menu (Year / Month / …) opens centred above the unit
    // button. It lives outside the bar, so its offset is measured from the
    // button rather than hard-coded: the window toggle before the button
    // (and the label's own width) move it.
    const containerRef = useRef<HTMLDivElement>(null);
    const unitButtonRef = useRef<HTMLDivElement>(null);
    const [unitMenuLeft, setUnitMenuLeft] = useState<number | null>(null);
    const showWindowToggle = timelineMode === 'date' && !!maxRange;
    useLayoutEffect(() => {
        const button = unitButtonRef.current;
        const container = containerRef.current;
        if (!button || !container) return;
        const measure = () => {
            const b = button.getBoundingClientRect();
            const c = container.getBoundingClientRect();
            // 35 = half the menu's 70px width (.timesBox).
            setUnitMenuLeft(b.left - c.left + b.width / 2 - 35);
        };
        measure();
        if (typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver(measure);
        observer.observe(button);
        observer.observe(container);
        return () => observer.disconnect();
    }, [showWindowToggle, isIdMode, isNumericMode, isWindowMode]);
    const [infoTriggered, setInfoTriggerd] = useState(false);
    // The guide (viewing / uploading) from the map, on every brand; tenant
    // users (ADR-053) get it without the Uploading tab.
    const [guideOpen, setGuideOpen] = useState(false);
    const { isTenantUser } = useTenantSession();
    const [fieldPickerOpen, setFieldPickerOpen] = useState(false);

    // The Year/Month/… dropdown only makes sense in date mode; close it if
    // the mode changes underneath it (e.g. the viewer picks a numeric
    // field while it is open).
    useEffect(() => {
        if ((isIdMode || isNumericMode || isWindowMode) && timeNavOpen) {
            setTimeNavOpen(false);
        }
    }, [isIdMode, isNumericMode, isWindowMode, timeNavOpen, setTimeNavOpen]);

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
            // Window mode plays through the windows that hold items; a
            // slower tick gives each window's map time to be read.
            if (isWindowMode) {
                const playable = windowCounts
                    ? windowStarts.filter((_, i) => windowCounts[i] > 0)
                    : undefined;
                startAutoplay(900, step, maxRange, playable);
            } else {
                startAutoplay(500, step, maxRange);
            }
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
                ref={containerRef}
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

                    {showWindowToggle && (
                        <div
                            className={styles.windowToggle}
                            role="group"
                            aria-label="Timeline window"
                        >
                            {WINDOW_OPTIONS.map((option) => (
                                <button
                                    key={option.value}
                                    type="button"
                                    className={`${styles.windowOption} ${
                                        windowSize === option.value
                                            ? styles.windowOptionActive
                                            : ''
                                    }`}
                                    aria-pressed={windowSize === option.value}
                                    onClick={() => setWindowSize(option.value)}
                                >
                                    {option.label}
                                </button>
                            ))}
                        </div>
                    )}

                    {isIdMode ? (
                        <div className={styles.timeSelectButton}>Row</div>
                    ) : isNumericMode ? (
                        <div
                            className={`${styles.timeSelectButton} ${styles.fieldNameSlot}`}
                            title={numericSlotLabel}
                        >
                            {numericSlotLabel}
                        </div>
                    ) : isWindowMode ? null : (
                        <div
                            ref={unitButtonRef}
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
                        {maxRange && isWindowMode ? (
                            <WindowSlider
                                starts={windowStarts}
                                counts={windowCounts}
                                value={timelineRange}
                                size={windowSize}
                                utc={windowUtc}
                                onSelect={setWindowAt}
                            />
                        ) : maxRange && (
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
                            onClick={() => setGuideOpen(true)}
                            className={styles.navButton}
                            aria-label="Open the guide"
                            aria-haspopup="dialog"
                            title="Guide: viewing and uploading"
                        >
                            <FaCircleQuestion />
                        </button>
                    </div>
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
                {guideOpen && (
                    <GuideModal
                        onClose={() => setGuideOpen(false)}
                        showUploading={!isTenantUser}
                    />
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
                    style={
                        unitMenuLeft === null
                            ? undefined
                            : { marginLeft: unitMenuLeft }
                    }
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

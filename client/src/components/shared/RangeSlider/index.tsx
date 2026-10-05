import { useEffect, useState, useRef, useCallback } from 'react';
import DatePicker from 'react-datepicker';

import styles from './RangeSlider.module.css';

import { MONTH } from '@/constants';
import { AutoplayScale } from '@/types/AutoplayScale';
import Range from '@/types/Range';
import { formatTimelineValue, TimelineMode } from '@/utils/timeline';

import 'react-datepicker/dist/react-datepicker.css';

interface RangeSliderProps {
    min: number;
    max: number;
    value?: Range;
    step: number;
    labelScale: AutoplayScale;
    mode?: TimelineMode;
    // ADR-075: a custom (metadata) field pins its values to UTC — year
    // columns map to Jan 1 00:00 UTC, date strings through
    // `parseTimelineDate` — so labels and the date picker must read and
    // write UTC too, or viewers west of Greenwich see the previous year.
    // The built-in Object.date path keeps local-time semantics.
    utc?: boolean;
    onChange: ({ min, max }: { min: number; max: number }) => void;
}

// The DatePicker only speaks local time. In UTC mode we hand it a "local
// view" Date whose local wall-clock fields equal the UTC fields of the
// slider value, and translate its picks back the same way.
const toLocalView = (ms: number): Date => {
    const d = new Date(ms);
    return new Date(
        d.getUTCFullYear(),
        d.getUTCMonth(),
        d.getUTCDate(),
        d.getUTCHours(),
        d.getUTCMinutes()
    );
};

const fromLocalView = (d: Date): number =>
    Date.UTC(
        d.getFullYear(),
        d.getMonth(),
        d.getDate(),
        d.getHours(),
        d.getMinutes()
    );

const RangeSlider = ({
    min,
    max,
    value,
    step,
    onChange,
    labelScale,
    mode = 'date',
    utc = false,
}: RangeSliderProps) => {
    // Local state for smooth UI - updates immediately
    const [minValue, setMinValue] = useState(value ? value.min : min);
    const [maxValue, setMaxValue] = useState(value ? value.max : max);
    const [hovered, setHovered] = useState(false);
    const [clicked, setClicked] = useState(false);
    const [minInput, setMinInput] = useState(false);
    const [maxInput, setMaxInput] = useState(false);

    // Track if we're actively dragging
    const isDragging = useRef(false);
    const rafId = useRef<number | null>(null);
    const pendingUpdate = useRef<{ min: number; max: number } | null>(null);

    // Sync from external value when not dragging
    useEffect(() => {
        if (value && !isDragging.current) {
            setMinValue(value.min);
            setMaxValue(value.max);
        }
    }, [value]);

    // Use requestAnimationFrame for smooth updates to global state
    const scheduleUpdate = useCallback((newMin: number, newMax: number) => {
        pendingUpdate.current = { min: newMin, max: newMax };

        if (rafId.current === null) {
            rafId.current = requestAnimationFrame(() => {
                if (pendingUpdate.current) {
                    onChange(pendingUpdate.current);
                }
                rafId.current = null;
            });
        }
    }, [onChange]);

    // A native <input type="range"> only yields grid values min + k*step
    // that are <= max. With a fractional numeric step ((max-min)/1000,
    // ADR-075) the last grid point often lands one step short of max in
    // IEEE arithmetic, so the thumb could never reach the field's maximum
    // and every point parked at max (including all unmapped points) fell
    // out of the filter. Snap a value that lands strictly within one step
    // of a bound onto the bound; a value exactly one step away — the
    // integer grid of id/date/whole-number fields — is left alone so those
    // sliders keep their full resolution.
    const handleMinChange = (newDate: number) => {
        const snapped = newDate - min < step ? min : newDate;
        const newMinVal = Math.min(snapped, maxValue - step);
        setMinValue(newMinVal); // Update local state immediately
        scheduleUpdate(newMinVal, maxValue);
    };

    const handleMaxChange = (newDate: number) => {
        const snapped = max - newDate < step ? max : newDate;
        const newMaxVal = Math.max(snapped, minValue + step);
        setMaxValue(newMaxVal); // Update local state immediately
        scheduleUpdate(minValue, newMaxVal);
    };

    const handleDragStart = () => {
        isDragging.current = true;
    };

    const handleDragEnd = () => {
        isDragging.current = false;
        // Ensure final value is committed
        onChange({ min: minValue, max: maxValue });
    };

    const minPos = ((minValue - min) / (max - min)) * 100;
    const maxPos = ((maxValue - min) / (max - min)) * 100;

    const minDate = new Date(minValue);
    const maxDate = new Date(maxValue);

    const isIdMode = mode === 'id';
    // ADR-075: numeric metadata fields render plain numbers — no date
    // picker, same compact label as id mode.
    const isNumericMode = mode === 'numeric';
    const isPlainMode = isIdMode || isNumericMode;
    const smallLabel = isPlainMode || labelScale === AutoplayScale.Year;

    const formatPlainLabel = (value: number) =>
        isIdMode
            ? `#${Math.round(value)}`
            : formatTimelineValue(value, 'numeric');

    // Fractional numeric steps get `step="any"` so the browser never clips
    // the reachable range (see handleMin/MaxChange); the `step` prop then
    // only drives the mutual clamp between the two thumbs. Integer steps
    // keep the native grid, which always contains both bounds.
    const nativeStep =
        isNumericMode && !Number.isInteger(step) ? 'any' : step;
    // Stack the min thumb on top only when it is pinned against the right
    // edge (within one step of max), where it would otherwise be covered.
    const minOnTop = minValue >= max - step;

    const formatDateLabel = (date: Date) => {
        const month = MONTH[utc ? date.getUTCMonth() : date.getMonth()];
        const day = (utc ? date.getUTCDate() : date.getDate()).toString();
        const year = (
            utc ? date.getUTCFullYear() : date.getFullYear()
        ).toString();
        const hours = (utc ? date.getUTCHours() : date.getHours())
            .toString()
            .padStart(2, '0');
        const minutes = (utc ? date.getUTCMinutes() : date.getMinutes())
            .toString()
            .padStart(2, '0');
        // const seconds = date.getSeconds().toString().padStart(2, '0');

        switch (labelScale) {
            // case AutoplayScale.Second:
            //   return `${month} ${day}, ${year} ${hours}:${minutes}:${seconds}`;
            case AutoplayScale.Minute:
                return `${month} ${day}, ${year} ${hours}:${minutes}`;
            case AutoplayScale.Hour:
                return `${month} ${day}, ${year} ${hours}:00`;
            case AutoplayScale.Day:
                return `${month} ${day}, ${year}`;
            case AutoplayScale.Week:
                return `${month} ${day}, ${year}`;
            case AutoplayScale.Month:
                return `${month} ${year}`;
            case AutoplayScale.Year:
                return `${year}`;
        }
    };

    const getDatePickerProps = () => {
        switch (labelScale) {
            // case AutoplayScale.Second:
            //   return { showFullMonthYearPicker: true, showTimeSelect: true, timeIntervals: 1/60, dateFormat: "MMM d, yyyy HH:mm:ss", timeFormat: "HH:mm:ss" };
            case AutoplayScale.Minute:
                return {
                    showFullMonthYearPicker: true,
                    showTimeSelect: true,
                    timeIntervals: 1,
                    dateFormat: 'MMM d, yyyy HH:mm:ss',
                    timeFormat: 'HH:mm:ss',
                };
            case AutoplayScale.Hour:
                return {
                    showFullMonthYearPicker: true,
                    showTimeSelect: true,
                    timeIntervals: 60,
                    dateFormat: 'MMM d, yyyy HH:mm:ss',
                    timeFormat: 'HH:mm:ss',
                };
            case AutoplayScale.Day:
                return {
                    showFullMonthYearPicker: true,
                    dateFormat: 'MMM d, yyyy',
                };
            case AutoplayScale.Month:
                return { showMonthYearPicker: true, dateFormat: 'MMM yyyy' };
            case AutoplayScale.Year:
                return { showYearPicker: true, dateFormat: 'YYYY' };
        }
    };

    // Slider value ⇄ DatePicker Date (see `utc` above).
    const toPickerDate = (ms: number) => (utc ? toLocalView(ms) : new Date(ms));
    const fromPickerDate = (date: Date) => (utc ? fromLocalView(date) : +date);

    return (
        <div
            className={styles.wrapper}
            onMouseEnter={() => setHovered(true)}
            onMouseLeave={() => setHovered(false)}
        >
            <div
                className={styles.input_wrapper}
                onClick={() => setClicked(!clicked)}
            >
                <input
                    type="range"
                    value={minValue}
                    min={min}
                    max={max}
                    step={nativeStep}
                    onChange={(event) => handleMinChange(+event.target.value)}
                    onMouseDown={handleDragStart}
                    onMouseUp={handleDragEnd}
                    onTouchStart={handleDragStart}
                    onTouchEnd={handleDragEnd}
                    className={styles.input}
                    style={{
                        zIndex: minOnTop ? 4 : 3,
                        backgroundColor: 'blue',
                    }}
                />
                <input
                    type="range"
                    value={maxValue}
                    min={min}
                    max={max}
                    step={nativeStep}
                    onChange={(event) => handleMaxChange(+event.target.value)}
                    onMouseDown={handleDragStart}
                    onMouseUp={handleDragEnd}
                    onTouchStart={handleDragStart}
                    onTouchEnd={handleDragEnd}
                    className={styles.input}
                    style={{ zIndex: minOnTop ? 3 : 4 }}
                />
            </div>
            <div className={styles.control_wrapper}>
                <div
                    className={styles.control}
                    style={{ left: `${minPos}%` }}
                />
                <div className={styles.rail}>
                    <div
                        className={styles.inner_rail}
                        style={{
                            left: `${minPos}%`,
                            right: `${100 - maxPos}%`,
                        }}
                    />
                </div>
                <div
                    className={styles.control}
                    style={{ left: `${maxPos}%` }}
                />
            </div>
            <div className={styles.text_wrapper}>
                <div
                    className={styles.thumb_text}
                    style={{
                        left: `${minPos}%`,
                        display: hovered || clicked ? 'block' : 'none',
                        width: smallLabel ? '64px' : '160px',
                        marginLeft: smallLabel ? '-32px' : '-80px',
                    }}
                    onClick={() => !isPlainMode && setMinInput(true)}
                >
                    {isPlainMode ? (
                        formatPlainLabel(minValue)
                    ) : minInput ? (
                        <div className={styles.dateTimeContainer}>
                            <DatePicker
                                className={styles.dateInput}
                                placeholderText={`${formatDateLabel(minDate)}`}
                                selected={toPickerDate(minValue)}
                                onChange={(date: Date) =>
                                    handleMinChange(fromPickerDate(date))
                                }
                                onCalendarClose={() => setMinInput(false)}
                                {...getDatePickerProps()}
                                minDate={toPickerDate(min)}
                                maxDate={toPickerDate(max)}
                                startOpen
                            />
                        </div>
                    ) : (
                        formatDateLabel(minDate)
                    )}
                </div>
                <div
                    className={styles.thumb_text}
                    style={{
                        left: `${maxPos}%`,
                        display: hovered || clicked ? 'block' : 'none',
                        width: smallLabel ? '64px' : '160px',
                        marginLeft: smallLabel ? '-32px' : '-80px',
                    }}
                    onClick={() => !isPlainMode && setMaxInput(true)}
                >
                    {isPlainMode ? (
                        formatPlainLabel(maxValue)
                    ) : maxInput ? (
                        <div className={styles.dateTimeContainer}>
                            <DatePicker
                                className={styles.dateInput}
                                placeholderText={`${formatDateLabel(maxDate)}`}
                                selected={toPickerDate(maxValue)}
                                onChange={(date: Date) =>
                                    handleMaxChange(fromPickerDate(date))
                                }
                                onCalendarClose={() => setMaxInput(false)}
                                {...getDatePickerProps()}
                                minDate={toPickerDate(min)}
                                maxDate={toPickerDate(max)}
                                startOpen
                            />
                        </div>
                    ) : (
                        formatDateLabel(maxDate)
                    )}
                </div>
            </div>
        </div>
    );
};

export default RangeSlider;

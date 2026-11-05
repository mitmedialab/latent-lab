import { useMemo } from 'react';
import { FaChevronLeft, FaChevronRight } from 'react-icons/fa';

import styles from './WindowSlider.module.css';

import { MONTH } from '@/constants';
import Range from '@/types/Range';
import { getWindowStart, TimelineWindow } from '@/utils/timeline';

interface WindowSliderProps {
    // Ascending window starts spanning the data (getWindowStarts).
    starts: readonly number[];
    // Items per window, aligned with `starts` (countPerWindow). Drives the
    // histogram, the item count and empty-window skipping; omitted while
    // unknown, in which case every window is treated as non-empty.
    counts?: readonly number[];
    // The current window (the store's timelineRange).
    value: Range | undefined;
    size: Exclude<TimelineWindow, 'free'>;
    // Same rule as RangeSlider: custom fields are UTC, Object.date local.
    utc?: boolean;
    onSelect: (windowStart: number) => void;
}

const itemLabel = (n: number) => `${n.toLocaleString()} item${n === 1 ? '' : 's'}`;

// One-thumb slider over fixed calendar windows. A histogram of items per
// window sits behind the thumb so the viewer can see where the data is;
// dragging reaches every window, while the arrows hop over empty ones.
const WindowSlider = ({
    starts,
    counts,
    value,
    size,
    utc = false,
    onSelect,
}: WindowSliderProps) => {
    const current = value
        ? getWindowStart(value.min, size, utc)
        : (starts[0] ?? 0);
    // Index of the window containing `current` (the last start ≤ it).
    let index = 0;
    for (let i = 0; i < starts.length && starts[i] <= current; i++) index = i;
    const last = Math.max(starts.length - 1, 0);

    const hasData = (i: number) => !counts || counts[i] > 0;
    const findFrom = (from: number, dir: 1 | -1) => {
        for (let i = from + dir; i >= 0 && i <= last; i += dir) {
            if (hasData(i)) return i;
        }
        return -1;
    };
    const prevIndex = findFrom(index, -1);
    const nextIndex = findFrom(index, 1);

    // One path for every bar (a weekly view can have 1000+ windows).
    // sqrt scale keeps sparse windows visible next to a busy one.
    const barsPath = useMemo(() => {
        if (!counts || counts.length === 0) return '';
        const max = Math.max(...counts);
        if (max <= 0) return '';
        let d = '';
        counts.forEach((c, i) => {
            if (c <= 0) return;
            const h = Math.max(0.12, Math.sqrt(c / max));
            d += `M${i - 0.42} 1V${1 - h}H${i + 0.42}V1Z`;
        });
        return d;
    }, [counts]);
    const currentHeight =
        counts && counts[index] > 0
            ? Math.max(0.12, Math.sqrt(counts[index] / Math.max(...counts)))
            : 0;

    const d = new Date(current);
    const month = MONTH[utc ? d.getUTCMonth() : d.getMonth()];
    const year = utc ? d.getUTCFullYear() : d.getFullYear();
    const label =
        size === 'year'
            ? `${year}`
            : size === 'month'
            ? `${month} ${year}`
            : `Week of ${month} ${utc ? d.getUTCDate() : d.getDate()}, ${year}`;
    const count = counts ? counts[index] : undefined;
    const position = `${size === 'year' ? 'Year' : size === 'month' ? 'Month' : 'Week'} ${index + 1} of ${starts.length}`;

    // Bar i is centred where the native thumb sits for value i, i.e. at
    // i / last of the thumb's travel; the viewBox spans 0..last for that.
    const viewWidth = Math.max(last, 1);

    return (
        <div className={styles.wrapper}>
            <button
                type="button"
                className={styles.stepButton}
                onClick={() => onSelect(starts[prevIndex])}
                disabled={prevIndex < 0}
                aria-label={`Previous ${size} with items`}
                title={`Previous ${size} with items`}
            >
                <FaChevronLeft />
            </button>
            <div className={styles.track}>
                <svg
                    className={styles.histogram}
                    viewBox={`0 0 ${viewWidth} 1`}
                    preserveAspectRatio="none"
                    aria-hidden="true"
                >
                    <path className={styles.bars} d={barsPath} />
                    {currentHeight > 0 && (
                        <rect
                            className={styles.currentBar}
                            x={index - 0.42}
                            y={1 - currentHeight}
                            width={0.84}
                            height={currentHeight}
                        />
                    )}
                </svg>
                <div className={styles.baseline} />
                <input
                    type="range"
                    className={styles.input}
                    min={0}
                    max={last}
                    step={1}
                    value={index}
                    onChange={(e) => {
                        const start = starts[+e.target.value];
                        if (start !== undefined) onSelect(start);
                    }}
                    aria-label={`Timeline ${size}`}
                    aria-valuetext={
                        count === undefined
                            ? label
                            : `${label}, ${itemLabel(count)}`
                    }
                    disabled={starts.length <= 1}
                />
            </div>
            <button
                type="button"
                className={styles.stepButton}
                onClick={() => onSelect(starts[nextIndex])}
                disabled={nextIndex < 0}
                aria-label={`Next ${size} with items`}
                title={`Next ${size} with items`}
            >
                <FaChevronRight />
            </button>
            <div className={styles.label} title={position}>
                <span className={styles.labelDate}>{label}</span>
                {count !== undefined && (
                    <span
                        className={`${styles.count} ${
                            count === 0 ? styles.countEmpty : ''
                        }`}
                    >
                        {count === 0 ? 'no items' : itemLabel(count)}
                    </span>
                )}
            </div>
        </div>
    );
};

export default WindowSlider;

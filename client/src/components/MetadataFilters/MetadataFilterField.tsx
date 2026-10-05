import React, { useMemo, useCallback } from 'react';
import styles from './MetadataFilters.module.css';

interface MetadataFilterFieldProps {
    field: string;
    // Values for the histogram: the field's full column once loaded, or the
    // metadata summary's sample before that (`sampled`).
    values: number[];
    // Number of items carrying a value server-side (the label); defaults
    // to values.length.
    itemCount?: number;
    sampled?: boolean;
    min: number;
    max: number;
    dataMin: number;
    dataMax: number;
    enabled: boolean;
    onRangeChange: (min: number, max: number) => void;
    onToggle: (enabled: boolean) => void;
}

const NUM_BINS = 20;

const MetadataFilterField: React.FC<MetadataFilterFieldProps> = ({
    field,
    values,
    itemCount,
    sampled = false,
    min,
    max,
    dataMin,
    dataMax,
    enabled,
    onRangeChange,
    onToggle,
}) => {
    // Calculate histogram bins
    const histogram = useMemo(() => {
        if (values.length === 0 || dataMax === dataMin) {
            return Array(NUM_BINS).fill(0);
        }

        const binWidth = (dataMax - dataMin) / NUM_BINS;
        const bins = Array(NUM_BINS).fill(0);

        values.forEach((value) => {
            if (value >= dataMin && value <= dataMax) {
                const binIndex = Math.min(
                    Math.floor((value - dataMin) / binWidth),
                    NUM_BINS - 1
                );
                bins[binIndex]++;
            }
        });

        return bins;
    }, [values, dataMin, dataMax]);

    const maxBinCount = Math.max(...histogram, 1);

    // Calculate which bins are in the selected range
    const getBarStyle = useCallback(
        (binIndex: number) => {
            const binWidth = (dataMax - dataMin) / NUM_BINS;
            const binStart = dataMin + binIndex * binWidth;
            const binEnd = binStart + binWidth;

            const inRange = binEnd >= min && binStart <= max;
            const height = (histogram[binIndex] / maxBinCount) * 100;

            return {
                height: `${Math.max(height, 2)}%`,
                backgroundColor: enabled && inRange ? '#7499F0' : '#D9D9D9',
                opacity: enabled ? 1 : 0.5,
            };
        },
        [histogram, min, max, dataMin, dataMax, maxBinCount, enabled]
    );

    // Format value for display
    const formatValue = (value: number) => {
        if (Math.abs(value) >= 1000000) {
            return (value / 1000000).toFixed(1) + 'M';
        } else if (Math.abs(value) >= 1000) {
            return (value / 1000).toFixed(1) + 'K';
        } else if (Number.isInteger(value)) {
            return value.toString();
        }
        return value.toFixed(2);
    };

    // Handle slider changes
    const handleMinChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        const newMin = parseFloat(e.target.value);
        if (newMin <= max) {
            onRangeChange(newMin, max);
        }
    };

    const handleMaxChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        const newMax = parseFloat(e.target.value);
        if (newMax >= min) {
            onRangeChange(min, newMax);
        }
    };

    const minPos = ((min - dataMin) / (dataMax - dataMin)) * 100;
    const maxPos = ((max - dataMin) / (dataMax - dataMin)) * 100;

    return (
        <div className={styles.filterField}>
            <div className={styles.filterHeader}>
                <label className={styles.filterCheckbox}>
                    <input
                        type="checkbox"
                        checked={enabled}
                        onChange={(e) => onToggle(e.target.checked)}
                    />
                    <span className={styles.filterLabel}>{field}</span>
                </label>
                <span
                    className={styles.filterCount}
                    title={sampled ? 'Histogram from a sample of the values' : undefined}
                >
                    {itemCount ?? values.length} items
                </span>
            </div>

            <div className={styles.histogramContainer}>
                {histogram.map((_, index) => (
                    <div
                        key={index}
                        className={styles.histogramBar}
                        style={getBarStyle(index)}
                    />
                ))}
            </div>

            <div className={styles.rangeSliderContainer}>
                <div className={styles.rangeTrack}>
                    <div
                        className={styles.rangeHighlight}
                        style={{
                            left: `${minPos}%`,
                            width: `${maxPos - minPos}%`,
                        }}
                    />
                </div>
                <input
                    type="range"
                    className={styles.rangeInput}
                    min={dataMin}
                    max={dataMax}
                    step={(dataMax - dataMin) / 100}
                    value={min}
                    onChange={handleMinChange}
                />
                <input
                    type="range"
                    className={styles.rangeInput}
                    min={dataMin}
                    max={dataMax}
                    step={(dataMax - dataMin) / 100}
                    value={max}
                    onChange={handleMaxChange}
                />
            </div>

            <div className={styles.rangeLabels}>
                <span>{formatValue(min)}</span>
                <span>{formatValue(max)}</span>
            </div>
        </div>
    );
};

export default MetadataFilterField;

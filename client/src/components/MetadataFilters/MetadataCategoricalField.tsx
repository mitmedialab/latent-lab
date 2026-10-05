import React, { useMemo, useState } from 'react';
import styles from './MetadataFilters.module.css';

/**
 * Rows rendered at once. A text column of a 100k-row dataset (patent ids,
 * titles, URLs) has as many distinct values as rows: rendering one
 * checkbox row per value put 1.7 million DOM nodes on the page and froze
 * the tab for 18 s (Chrome's "Page Unresponsive"). The list is now a
 * window: at most this many rows, narrowed by the search box; the counts
 * still describe every value.
 */
export const CATEGORY_RENDER_LIMIT = 200;

interface MetadataCategoricalFieldProps {
    field: string;
    allValues: string[];
    selectedValues: Set<string>;
    enabled: boolean;
    objectCount: number;
    /** True number of distinct values when `allValues` is the server's capped list. */
    uniqueCount?: number;
    truncated?: boolean;
    onToggleValue: (value: string, selected: boolean) => void;
    onSelectAll: () => void;
    onDeselectAll: () => void;
    onToggle: (enabled: boolean) => void;
}

const MetadataCategoricalField: React.FC<MetadataCategoricalFieldProps> = ({
    field,
    allValues,
    selectedValues,
    enabled,
    objectCount,
    uniqueCount,
    truncated,
    onToggleValue,
    onSelectAll,
    onDeselectAll,
    onToggle,
}) => {
    const [query, setQuery] = useState('');
    const allSelected = selectedValues.size === allValues.length;
    const noneSelected = selectedValues.size === 0;
    const totalDistinct = uniqueCount ?? allValues.length;

    const { visible, matching } = useMemo(() => {
        const q = query.trim().toLowerCase();
        const matched = q
            ? allValues.filter((v) => v.toLowerCase().includes(q))
            : allValues;
        return { visible: matched.slice(0, CATEGORY_RENDER_LIMIT), matching: matched.length };
    }, [allValues, query]);
    const needsSearch = allValues.length > CATEGORY_RENDER_LIMIT || truncated;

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
                <span className={styles.filterCount}>{objectCount} items</span>
            </div>

            <div className={styles.categoryContainer}>
                <div className={styles.categoryActions}>
                    <button
                        className={styles.categoryActionButton}
                        onClick={onSelectAll}
                        disabled={allSelected}
                    >
                        All
                    </button>
                    <button
                        className={styles.categoryActionButton}
                        onClick={onDeselectAll}
                        disabled={noneSelected}
                    >
                        None
                    </button>
                    <span className={styles.categorySelectedCount}>
                        {selectedValues.size}/{allValues.length}
                    </span>
                </div>
                {needsSearch && (
                    <input
                        type="search"
                        className={styles.categorySearch}
                        placeholder={`Search ${totalDistinct.toLocaleString()} values…`}
                        aria-label={`Search ${field} values`}
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                    />
                )}
                <div className={styles.categoryList}>
                    {visible.map((value) => (
                        <label key={value} className={styles.categoryItem}>
                            <input
                                type="checkbox"
                                checked={selectedValues.has(value)}
                                onChange={(e) => onToggleValue(value, e.target.checked)}
                            />
                            <span className={styles.categoryLabel}>{value}</span>
                        </label>
                    ))}
                </div>
                {(matching > visible.length || truncated) && (
                    <p className={styles.categoryNote}>
                        {matching > visible.length
                            ? `Showing ${visible.length} of ${matching.toLocaleString()} matching values — type to narrow.`
                            : null}
                        {truncated
                            ? ` Only the first ${allValues.length.toLocaleString()} of ${totalDistinct.toLocaleString()} distinct values are listed.`
                            : null}
                    </p>
                )}
            </div>
        </div>
    );
};

export default MetadataCategoricalField;

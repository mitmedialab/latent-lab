import React, { useEffect, useMemo, useRef, useCallback } from 'react';
import { FaFilter } from 'react-icons/fa6';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useMetadataFiltersStore, MetadataFilter, NumericFilter, CategoricalFilter } from '@/stores/useMetadataFiltersStore';
import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import MetadataFilterField from './MetadataFilterField';
import MetadataCategoricalField from './MetadataCategoricalField';
import styles from './MetadataFilters.module.css';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { arrayExtent } from '@/utils';
import { useMetadataFields, useRequireMetadataFields } from '@/hooks/useMetadataFields';
import { fieldValueCount, hasFieldValues } from '@/utils/timeline';

interface MetadataFiltersProps {
    data: Data[];
    dataset: Dataset;
}

// One field as useMetadataFields serves it: the summary view (no values;
// count / min / max / sample) until the panel needs the column, then with
// its values.
interface NumericFieldFromAPI {
    name: string;
    type: string;
    values: Array<{ object_id: number; value: number }>;
    is_numeric: true;
    is_categorical: false;
    count?: number;
    min?: number;
    max?: number;
    sample?: number[];
}

interface CategoricalFieldFromAPI {
    name: string;
    type: string;
    values: Array<{ object_id: number; value: string }>;
    is_numeric: false;
    is_categorical: true;
    unique_values: string[];
    unique_count?: number;
    unique_values_truncated?: boolean;
    count?: number;
    sample?: string[];
}

type MetadataFieldFromAPI = NumericFieldFromAPI | CategoricalFieldFromAPI;

// Stable "no fields yet" value for useMetadataFields (an inline [] would
// change identity every render).
const NO_FIELDS: MetadataFieldFromAPI[] = [];

// Built-in fields from Data type (only Date and clustering-related)
const getBuiltinFields = (dataset: Dataset) => {
    const clusteringMethod = dataset?.settings?.clustering_method;
    const clusterLabel = clusteringMethod === 'hdbscan' ? 'HDBSCAN Cluster' : 'K-Means Cluster';
    return [
        { key: 'date', label: 'Date', isDate: true },
        { key: 'cluster', label: clusterLabel, isDate: false },
    ];
};

const MetadataFilters: React.FC<MetadataFiltersProps> = ({ data, dataset }) => {
    const BUILTIN_FIELDS = useMemo(() => getBuiltinFields(dataset), [dataset]);
    const { metadataFiltersPanelOpen } = useUIPanelStore();
    const {
        filters,
        setFilter,
        updateFilterRange,
        toggleCategoryValue,
        selectAllCategories,
        deselectAllCategories,
        toggleFilter,
        setFilteredObjectIds,
        fieldsRequested,
        setFieldsLoaded,
    } = useMetadataFiltersStore();

    // Lazy metadata (shared with the page): the summary lists every field
    // with its count, numeric min/max and a value sample — enough to build
    // and draw every filter. A field's per-object values are fetched only
    // when a filter on it is enabled (it cannot apply without them), or for
    // every field when the chat agent asks (`fieldsRequested`: it may filter
    // any field with the panel closed). `setFieldsLoaded(true)` then tells the
    // agent dispatcher the value maps below are complete.
    const { metadata, metadataLoading } = useMetadataFields(dataset?.slug ?? undefined, NO_FIELDS);
    const metadataFields = useMemo(
        () =>
            (metadata ?? []).filter(
                (f: MetadataFieldFromAPI) =>
                    (f.is_numeric || f.is_categorical) && fieldValueCount(f) > 0
            ) as MetadataFieldFromAPI[],
        [metadata]
    );
    const isLoading = metadataLoading && metadataFiltersPanelOpen;

    const builtinKeys = useMemo(() => new Set(BUILTIN_FIELDS.map((f) => f.key)), [BUILTIN_FIELDS]);
    const enabledApiFields = useMemo(
        () =>
            Array.from(filters.entries())
                .filter(([key, filter]) => filter.enabled && !builtinKeys.has(key))
                .map(([key]) => key)
                .sort(),
        [filters, builtinKeys]
    );
    useRequireMetadataFields(
        'filters',
        fieldsRequested ? 'all' : enabledApiFields.length > 0 ? enabledApiFields : null
    );
    useEffect(() => {
        if (!fieldsRequested || metadataLoading) return;
        if (metadataFields.every((f) => hasFieldValues(f))) setFieldsLoaded(true);
    }, [fieldsRequested, metadataLoading, metadataFields, setFieldsLoaded]);

    // Analyze built-in data fields to get statistics (numeric only)
    const builtinFieldStats = useMemo(() => {
        const stats: Map<string, { values: number[]; min: number; max: number; objectIds: number[] }> = new Map();

        BUILTIN_FIELDS.forEach(({ key, isDate }) => {
            const values: number[] = [];
            const objectIds: number[] = [];

            data.forEach((item) => {
                let value: number | undefined;

                if (key === 'date') {
                    const dateValue = item.date ? new Date(item.date).getTime() : undefined;
                    if (dateValue && !isNaN(dateValue)) {
                        value = dateValue;
                    }
                } else {
                    const rawValue = (item as any)[key];
                    if (typeof rawValue === 'number' && !isNaN(rawValue)) {
                        value = rawValue;
                    }
                }

                if (value !== undefined) {
                    values.push(value);
                    objectIds.push(item.object_id);
                }
            });

            if (values.length > 0) {
                // Single-pass extent — values can hold one entry per point
                // (~800k), which would overflow Math.min(...values).
                const [min, max] = arrayExtent(values);
                if (min !== max) {
                    stats.set(key, { values, min, max, objectIds });
                }
            }
        });

        return stats;
    }, [data]);

    // Process API metadata fields. Numeric extents come from the loaded
    // column when present, else from the summary's exact min/max; the
    // histogram draws the column or, until it is loaded, the sample.
    const apiNumericStats = useMemo(() => {
        const stats: Map<string, { values: number[]; min: number; max: number; count: number; loaded: boolean }> = new Map();

        metadataFields.forEach((field) => {
            if (!field.is_numeric) return;
            const loaded = hasFieldValues(field);
            let values: number[];
            let min: number | undefined;
            let max: number | undefined;
            if (loaded) {
                values = field.values.map((v) => v.value as number);
                [min, max] = arrayExtent(values);
            } else {
                values = (field.sample ?? []) as number[];
                min = field.min;
                max = field.max;
            }
            if (min === undefined || max === undefined || min === max) return;
            stats.set(field.name, { values, min, max, count: fieldValueCount(field), loaded });
        });

        return stats;
    }, [metadataFields]);

    const apiCategoricalStats = useMemo(() => {
        const stats: Map<
            string,
            { uniqueValues: string[]; count: number; loaded: boolean; uniqueCount: number; truncated: boolean }
        > = new Map();

        metadataFields.forEach((field) => {
            if (field.is_categorical) {
                const uniqueValues = field.unique_values ?? [];
                stats.set(field.name, {
                    uniqueValues,
                    count: fieldValueCount(field),
                    loaded: hasFieldValues(field),
                    uniqueCount: field.unique_count ?? uniqueValues.length,
                    truncated: !!field.unique_values_truncated,
                });
            }
        });

        return stats;
    }, [metadataFields]);

    // Build value maps for filtering — only for fields whose values are
    // loaded; a filter whose map is missing is skipped until they arrive.
    const apiNumericValueMap = useMemo(() => {
        const map = new Map<string, Map<number, number>>();
        metadataFields.forEach((field) => {
            if (field.is_numeric && hasFieldValues(field)) {
                const valueMap = new Map<number, number>();
                field.values.forEach((v) => {
                    valueMap.set(v.object_id, v.value as number);
                });
                map.set(field.name, valueMap);
            }
        });
        return map;
    }, [metadataFields]);

    const apiCategoricalValueMap = useMemo(() => {
        const map = new Map<string, Map<number, string>>();
        metadataFields.forEach((field) => {
            if (field.is_categorical && hasFieldValues(field)) {
                const valueMap = new Map<number, string>();
                field.values.forEach((v) => {
                    valueMap.set(v.object_id, v.value as string);
                });
                map.set(field.name, valueMap);
            }
        });
        return map;
    }, [metadataFields]);

    // Initialize filters when data changes
    useEffect(() => {
        // Initialize numeric filters (built-in + API)
        builtinFieldStats.forEach((stats, key) => {
            if (!filters.has(key)) {
                const builtinField = BUILTIN_FIELDS.find((f) => f.key === key);
                const label = builtinField?.label || key.replace(/_/g, ' ');

                setFilter(key, {
                    type: 'numeric',
                    field: label,
                    min: stats.min,
                    max: stats.max,
                    dataMin: stats.min,
                    dataMax: stats.max,
                    enabled: false,
                });
            }
        });

        apiNumericStats.forEach((stats, key) => {
            if (!filters.has(key)) {
                setFilter(key, {
                    type: 'numeric',
                    field: key.replace(/_/g, ' '),
                    min: stats.min,
                    max: stats.max,
                    dataMin: stats.min,
                    dataMax: stats.max,
                    enabled: false,
                });
            }
        });

        // Initialize categorical filters
        apiCategoricalStats.forEach((stats, key) => {
            if (!filters.has(key)) {
                setFilter(key, {
                    type: 'categorical',
                    field: key.replace(/_/g, ' '),
                    selectedValues: new Set(stats.uniqueValues), // Start with all selected
                    allValues: stats.uniqueValues,
                    enabled: false,
                });
            }
        });
    }, [builtinFieldStats, apiNumericStats, apiCategoricalStats, filters, setFilter]);

    // Throttled filter calculation for real-time updates while dragging
    const throttleRef = useRef<NodeJS.Timeout | null>(null);
    const lastFilterUpdate = useRef<number>(0);
    const THROTTLE_INTERVAL = 50;

    const calculateFilteredIds = useCallback(() => {
        const activeFilters = Array.from(filters.entries()).filter(([_, filter]) => {
            if (!filter.enabled) return false;

            if (filter.type === 'numeric') {
                return filter.min > filter.dataMin || filter.max < filter.dataMax;
            } else if (filter.type === 'categorical') {
                return filter.selectedValues.size < filter.allValues.length;
            }
            return false;
        });

        if (activeFilters.length === 0) {
            setFilteredObjectIds(null);
            return;
        }

        const matchingIds = new Set<number>();

        data.forEach((item) => {
            let matchesAll = true;

            for (const [key, filter] of activeFilters) {
                if (filter.type === 'numeric') {
                    let value: number | undefined;

                    const builtinField = BUILTIN_FIELDS.find((f) => f.key === key);
                    if (builtinField) {
                        if (key === 'date') {
                            const dateValue = item.date ? new Date(item.date).getTime() : undefined;
                            if (dateValue && !isNaN(dateValue)) {
                                value = dateValue;
                            }
                        } else {
                            const rawValue = (item as any)[key];
                            if (typeof rawValue === 'number' && !isNaN(rawValue)) {
                                value = rawValue;
                            }
                        }
                    } else {
                        const valueMap = apiNumericValueMap.get(key);
                        // Values still loading: the filter cannot apply yet.
                        if (!valueMap) continue;
                        value = valueMap.get(item.object_id);
                    }

                    if (value === undefined || value < filter.min || value > filter.max) {
                        matchesAll = false;
                        break;
                    }
                } else if (filter.type === 'categorical') {
                    const valueMap = apiCategoricalValueMap.get(key);
                    if (valueMap) {
                        const value = valueMap.get(item.object_id);
                        if (value === undefined || !filter.selectedValues.has(value)) {
                            matchesAll = false;
                            break;
                        }
                    }
                }
            }

            if (matchesAll) {
                matchingIds.add(item.object_id);
            }
        });

        setFilteredObjectIds(matchingIds);
    }, [filters, data, apiNumericValueMap, apiCategoricalValueMap, setFilteredObjectIds]);

    // Calculate filtered object IDs when filters change (throttled for smooth dragging)
    useEffect(() => {
        const now = Date.now();
        const timeSinceLastUpdate = now - lastFilterUpdate.current;

        if (timeSinceLastUpdate >= THROTTLE_INTERVAL) {
            lastFilterUpdate.current = now;
            calculateFilteredIds();
        } else {
            if (throttleRef.current) {
                clearTimeout(throttleRef.current);
            }
            throttleRef.current = setTimeout(() => {
                lastFilterUpdate.current = Date.now();
                calculateFilteredIds();
            }, THROTTLE_INTERVAL - timeSinceLastUpdate);
        }

        return () => {
            if (throttleRef.current) {
                clearTimeout(throttleRef.current);
            }
        };
    }, [filters, calculateFilteredIds]);

    const handleRangeChange = (key: string, min: number, max: number) => {
        updateFilterRange(key, min, max);
        const filter = filters.get(key);
        if (filter && !filter.enabled) {
            toggleFilter(key, true);
        }
    };

    const handleCategoryToggle = (key: string, value: string, selected: boolean) => {
        toggleCategoryValue(key, value, selected);
        const filter = filters.get(key);
        if (filter && !filter.enabled) {
            toggleFilter(key, true);
        }
    };

    const handleToggle = (key: string, enabled: boolean) => {
        toggleFilter(key, enabled);
    };

    const handleClearAll = () => {
        filters.forEach((filter, key) => {
            if (filter.type === 'numeric') {
                setFilter(key, {
                    ...filter,
                    min: filter.dataMin,
                    max: filter.dataMax,
                    enabled: false,
                });
            } else if (filter.type === 'categorical') {
                setFilter(key, {
                    ...filter,
                    selectedValues: new Set(filter.allValues),
                    enabled: false,
                });
            }
        });
        setFilteredObjectIds(null);
    };

    const activeFilterCount = Array.from(filters.values()).filter((f) => {
        if (!f.enabled) return false;
        if (f.type === 'numeric') {
            return f.min > f.dataMin || f.max < f.dataMax;
        } else if (f.type === 'categorical') {
            return f.selectedValues.size < f.allValues.length;
        }
        return false;
    }).length;

    // Get ordered list of fields (built-in first, then API numeric, then categorical)
    const orderedFieldKeys = useMemo(() => {
        const builtinKeys = BUILTIN_FIELDS.map((f) => f.key).filter((k) =>
            builtinFieldStats.has(k)
        );
        const apiNumericKeys = Array.from(apiNumericStats.keys());
        const apiCategoricalKeys = Array.from(apiCategoricalStats.keys());
        return [...builtinKeys, ...apiNumericKeys, ...apiCategoricalKeys];
    }, [builtinFieldStats, apiNumericStats, apiCategoricalStats]);

    const totalFieldCount = orderedFieldKeys.length;

    return (
        <ToolbarPanel
            isOpen={metadataFiltersPanelOpen}
            title="Metadata Filters"
            icon={<FaFilter size={20} />}
            description="Filter data points by metadata values. Adjust range sliders or select categories to highlight matching items. Items outside the filter will be grayed out."
        >
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Active Filters
                    {activeFilterCount > 0 && (
                        <span className={styles.activeFilterCount} style={{ marginLeft: '8px' }}>
                            {activeFilterCount}
                        </span>
                    )}
                </div>

                {isLoading ? (
                    <p className={styles.noFilters}>Loading metadata fields...</p>
                ) : totalFieldCount === 0 ? (
                    <p className={styles.noFilters}>
                        No filterable fields found in this dataset.
                    </p>
                ) : (
                    <>
                        <div className={styles.filtersScrollContainer}>
                            {orderedFieldKeys.map((key) => {
                                const filter = filters.get(key);
                                if (!filter) return null;

                                if (filter.type === 'numeric') {
                                    const builtinStats = builtinFieldStats.get(key);
                                    const apiStats = apiNumericStats.get(key);
                                    const stats = builtinStats || apiStats;

                                    if (!stats) return null;

                                    return (
                                        <MetadataFilterField
                                            key={key}
                                            field={filter.field}
                                            values={stats.values}
                                            itemCount={apiStats ? apiStats.count : undefined}
                                            sampled={apiStats ? !apiStats.loaded : false}
                                            min={filter.min}
                                            max={filter.max}
                                            dataMin={filter.dataMin}
                                            dataMax={filter.dataMax}
                                            enabled={filter.enabled}
                                            onRangeChange={(min, max) => handleRangeChange(key, min, max)}
                                            onToggle={(enabled) => handleToggle(key, enabled)}
                                        />
                                    );
                                } else if (filter.type === 'categorical') {
                                    const stats = apiCategoricalStats.get(key);
                                    if (!stats) return null;

                                    return (
                                        <MetadataCategoricalField
                                            key={key}
                                            field={filter.field}
                                            allValues={filter.allValues}
                                            selectedValues={filter.selectedValues}
                                            enabled={filter.enabled}
                                            objectCount={stats.count}
                                            uniqueCount={stats.uniqueCount}
                                            truncated={stats.truncated}
                                            onToggleValue={(value, selected) => handleCategoryToggle(key, value, selected)}
                                            onSelectAll={() => selectAllCategories(key)}
                                            onDeselectAll={() => deselectAllCategories(key)}
                                            onToggle={(enabled) => handleToggle(key, enabled)}
                                        />
                                    );
                                }

                                return null;
                            })}
                        </div>

                        <button
                            className={styles.clearButton}
                            onClick={handleClearAll}
                            disabled={activeFilterCount === 0}
                        >
                            Clear All Filters
                        </button>
                    </>
                )}
            </div>
        </ToolbarPanel>
    );
};

export default MetadataFilters;

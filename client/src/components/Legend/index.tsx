import React, { useMemo, useState, useRef, useEffect } from 'react';
import { FaSearch } from 'react-icons/fa';
import { FaChevronDown, FaChevronUp } from 'react-icons/fa6';
import { CgCloseO } from 'react-icons/cg';

import styles from './Legend.module.css';

import Dataset from '@/types/Dataset';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';

import { useTopicManagementStore } from '@/stores/useTopicManagementStore';
import { useColorMaps, SizeByData } from '@/hooks/useColorMaps';
import { useIsMobile } from '@/hooks/useIsMobile';
import {
    createLegendMap,
    createDatasetLegendMap,
    createHybridLegendMap,
    createMetadataLegendMap,
    createSubClusterLegendMap,
    HybridLegendEntry,
    NOISE_LABEL,
} from '@/components/Visualization/utils/data';

import type { ColorByFieldType } from '@/stores/useVisualizationConfigStore';
import ClusterLabel from '@/types/ClusterLabel';
import PlatformGlyph from '@/components/brand/mirror/PlatformGlyph';
import { PLATFORM_DISCLAIMER, PLATFORM_GROUP_KEYS } from '@/lib/brand/mirror/cloud';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

// Algorithmic Mirror (ADR-074): on that deployment the merge writes each
// row's platform into `group`, so the "Group" colouring IS the handoff's
// "dot colour = platform" — the option is named for what it is there, the
// platform rows carry their brand glyph, and the swatch glows in its hue.
// Presentation only; the colouring itself is the same code path.
const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';
import {
    buildLegendSearchKeys,
    hybridEntryMatches,
    legendEntryMatches,
    normalizeLegendQuery,
} from './legendSearch';

// Legend keys that map onto HDBSCAN noise (-1 cluster id, or the explicit
// "noise" sentinel set in createColorMap) get a friendlier display label.
const formatLegendKey = (key: string): string =>
    key === '-1' || key === NOISE_LABEL ? NOISE_LABEL : key;

// Trim very long floats to ~4 significant digits for the continuous legend
// range labels so the slider's snapped values stay readable on a narrow panel.
const formatRangeLabel = (val: number): string => {
    if (!Number.isFinite(val)) return String(val);
    if (val === 0) return '0';
    const abs = Math.abs(val);
    if (abs >= 1000 || abs < 0.001) return val.toExponential(2);
    if (abs >= 100) return val.toFixed(1);
    if (abs >= 10) return val.toFixed(2);
    if (abs >= 1) return val.toFixed(3);
    return val.toFixed(4);
};

// Humanize a byte count into a friendly, readable unit (13691 → "14 KB",
// 3.8e7 → "38 MB", 1.2e9 → "1.2 GB"). Raw byte values are unreadable in the
// size-by legend; used only for byte/size fields. Keeps ~2 significant
// figures (one decimal below 10) so nearby values stay distinct — earlier
// order-of-magnitude rounding collapsed e.g. 38 MB and 57 MB to "100 MB".
const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
const formatBytes = (bytes: number): string => {
    if (!isFinite(bytes) || bytes <= 0) return '0 B';
    const unitIdx = Math.min(
        Math.floor(Math.log10(bytes) / 3),
        BYTE_UNITS.length - 1
    );
    const value = bytes / Math.pow(1000, unitIdx);
    const rounded = value < 10 ? Math.round(value * 10) / 10 : Math.round(value);
    return `${rounded} ${BYTE_UNITS[unitIdx]}`;
};

interface LegendProps {
    groupByDataset: boolean;
    allDatasets: Dataset[];
    colorSchemes: Record<string, (t: number) => string>;
    metadata?: any[];
    continuousRange?: { min: number; max: number } | null;
    sizeByData?: SizeByData;
    clusterLabels?: ClusterLabel[];
}

const Legend = ({ groupByDataset, allDatasets, colorSchemes, metadata, continuousRange, sizeByData, clusterLabels }: LegendProps) => {
    const { isMobileLandscape } = useIsMobile();
    // Collapsible state for mobile
    const [sizeByCollapsed, setSizeByCollapsed] = useState(true);
    const [colorByCollapsed, setColorByCollapsed] = useState(true);

    // Search state
    const [searchQuery, setSearchQuery] = useState('');

    // UI Panel store
    const { tableHeight, listViewSelected, setLegendHeight } = useUIPanelStore();

    // Track legend height for SelectionPanel constraint
    const legendRef = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const el = legendRef.current;
        if (!el) return;
        const observer = new ResizeObserver(() => {
            if (el) setLegendHeight(el.offsetHeight);
        });
        observer.observe(el);
        return () => observer.disconnect();
    }, [setLegendHeight]);

    // Visualization Config store
    const { useClusterTopic, useClustering, clusteringViewMethod, colorByField, colorByFieldType, setColorByField, selectedPalette, sizeByField, sizeByFieldType, setSizeByField, activeHierarchyLevel, subClusterColorMap, subClusterAssignments, colorRangeOverride, setColorRangeOverride, legendZOrder, setLegendZOrder } =
        useVisualizationConfigStore();

    // Topic editing is only available for bottom-up labels (not HDBSCAN top-down)
    const allowTopicEditing = useClusterTopic && clusteringViewMethod !== 'hdbscan';

    // Color maps
    const { colorMap, datasetColorMap, hybridColorMap, datasetBaseColors, metadataColorMap } = useColorMaps(colorSchemes, metadata);

    // Determine if we're in metadata color mode
    const isMetadataMode = colorByField !== 'group' && colorByField !== 'cluster_topic' && colorByField !== 'cluster';
    const isContinuous = colorByFieldType === 'continuous';

    // Create legend maps — built from the full color maps (not viewport-filtered
    // dataInView) so every category is always visible in the legend.
    const legendMap = useMemo(() => {
        if (isMetadataMode && metadataColorMap) {
            return createMetadataLegendMap(metadataColorMap);
        }
        // When HDBSCAN is active and zoomed to a sub-cluster level, show
        // sub-cluster labels. Gate on the SAME store-backed sub-cluster state
        // the dots use (subClusterAssignments / subClusterColorMap), NOT this
        // component's own clusterLabels prop — the prop comes from a separate
        // useClusterLabels fetch than the map's, so gating on it let the legend
        // fall back to base colors while the dots were already showing
        // sub-cluster colors. clusterLabels is still used only to resolve the
        // label text for each key.
        if (
            colorByField === 'cluster' &&
            clusteringViewMethod === 'hdbscan' &&
            activeHierarchyLevel > 0 &&
            subClusterAssignments.size > 0 &&
            subClusterColorMap.size > 0
        ) {
            return createSubClusterLegendMap(
                activeHierarchyLevel,
                clusterLabels ?? [],
                subClusterColorMap,
                subClusterAssignments.get(activeHierarchyLevel)
            );
        }
        return createLegendMap(
            [],
            colorMap,
            useClusterTopic,
            useClustering
        );
    }, [colorMap, useClusterTopic, useClustering, isMetadataMode, metadataColorMap, colorByField, clusteringViewMethod, activeHierarchyLevel, clusterLabels, subClusterColorMap, subClusterAssignments]);

    const datasetLegendMap = useMemo(
        () => createDatasetLegendMap([], datasetColorMap),
        [datasetColorMap]
    );

    // Create hybrid legend entries for multi-dataset comparison
    const hybridLegendEntries = useMemo(
        () =>
            groupByDataset
                ? createHybridLegendMap(
                      [],
                      hybridColorMap,
                      datasetBaseColors,
                      useClusterTopic,
                      useClustering
                  )
                : [],
        [hybridColorMap, datasetBaseColors, useClusterTopic, useClustering, groupByDataset]
    );

    const idToName = useMemo(() => {
        const map = new Map<number, string>();
        allDatasets.forEach((dataset) => {
            map.set(dataset.id, dataset.name);
        });
        return map;
    }, [allDatasets]);

    // Visualization Selection store
    const {
        selectedGroups,
        allGroupNames,
        setSelectedGroups,
        toggleSelectedGroup,
        hoveredLegendKey,
        setLegendSearchKeys,
    } = useVisualizationSelectionStore();

    // Legend search also drives the map: every category that survives the
    // search box keeps its colour, everything else grays out (the same
    // treatment metadata filters and keyword search give non-matches). The
    // published key set is built from the SAME predicates that filter the
    // rows below, in whichever mode the legend is currently rendering, so
    // the list and the map can never disagree. Continuous colouring has no
    // rows (and no search box), so it never dims anything.
    const normalizedSearch = normalizeLegendQuery(searchQuery);
    const searchKeys = useMemo(() => {
        if (!normalizedSearch) return null;
        if (isMetadataMode && isContinuous) return null;
        if (groupByDataset && !isMetadataMode) {
            return buildLegendSearchKeys(normalizedSearch, {
                groupByDataset: true,
                entries: [],
                hybridEntries: hybridLegendEntries,
                datasetName: (id) => idToName.get(id) || String(id),
            });
        }
        return buildLegendSearchKeys(normalizedSearch, {
            groupByDataset: false,
            entries: legendMap.entries(),
            formatKey: isMetadataMode ? undefined : formatLegendKey,
        });
    }, [normalizedSearch, isMetadataMode, isContinuous, groupByDataset, hybridLegendEntries, legendMap, idToName]);

    useEffect(() => {
        setLegendSearchKeys(searchKeys);
    }, [searchKeys, setLegendSearchKeys]);

    // A legend that goes away (dataset switch, panel unmount) must not leave
    // the map dimmed by a search box nobody can see any more.
    useEffect(() => () => setLegendSearchKeys(null), [setLegendSearchKeys]);

    // Resting legend order is alphabetical (numeric-aware so cluster ids sort
    // 1,2,…,10 instead of 1,10,2). When the user has drag-reordered entries
    // (legendZOrder), that order wins: entries follow it top-first, and any
    // key not in it (e.g. new categories after a re-cluster) keeps its
    // alphabetical slot after the ordered ones. The map's dot layer draws in
    // this same order — topmost entry renders above every other category.
    const baseOrderedEntries = useMemo(() => {
        const entries = Array.from(legendMap.entries());
        entries.sort((a, b) =>
            formatLegendKey(String(a[0])).localeCompare(
                formatLegendKey(String(b[0])),
                undefined,
                { numeric: true, sensitivity: 'base' }
            )
        );
        if (legendZOrder && legendZOrder.length > 0) {
            const priority = new Map<string, number>();
            legendZOrder.forEach((key, i) => priority.set(key, i));
            // Array.prototype.sort is stable, so unranked entries keep their
            // alphabetical order among themselves.
            entries.sort((a, b) => {
                const pa = priority.get(String(a[0]));
                const pb = priority.get(String(b[0]));
                if (pa !== undefined && pb !== undefined) return pa - pb;
                if (pa !== undefined) return -1;
                if (pb !== undefined) return 1;
                return 0;
            });
        }
        return entries;
    }, [legendMap, legendZOrder]);

    // When a datapoint is hovered on the map its category is lifted to the
    // top of the list; on unhover the list reverts to the base order.
    const orderedLegendEntries = useMemo(() => {
        if (hoveredLegendKey == null) return baseOrderedEntries;
        const entries = [...baseOrderedEntries];
        const idx = entries.findIndex(
            ([key]) => String(key) === String(hoveredLegendKey)
        );
        if (idx > 0) {
            const [hit] = entries.splice(idx, 1);
            entries.unshift(hit);
        }
        return entries;
    }, [baseOrderedEntries, hoveredLegendKey]);

    // Drag-to-reorder state for the legend rows. Dropping onto a row makes
    // the dragged entry take that row's slot (before it when dragging up,
    // after it when dragging down). The full resulting order is stored so
    // the map's draw order matches the legend top-to-bottom.
    const [draggedKey, setDraggedKey] = useState<string | null>(null);
    const [dragOverKey, setDragOverKey] = useState<string | null>(null);

    const handleDragStart = (key: string) => (e: React.DragEvent) => {
        e.dataTransfer.effectAllowed = 'move';
        // Firefox requires data to be set for a drag to start.
        e.dataTransfer.setData('text/plain', key);
        setDraggedKey(key);
    };

    const handleDragEnd = () => {
        setDraggedKey(null);
        setDragOverKey(null);
    };

    const handleRowDragOver = (key: string) => (e: React.DragEvent) => {
        if (draggedKey == null) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        if (dragOverKey !== key) setDragOverKey(key);
    };

    const handleRowDrop = (targetKey: string) => (e: React.DragEvent) => {
        e.preventDefault();
        const sourceKey = draggedKey;
        setDraggedKey(null);
        setDragOverKey(null);
        if (sourceKey == null || sourceKey === targetKey) return;
        const keys = baseOrderedEntries.map(([key]) => String(key));
        const fromIdx = keys.indexOf(sourceKey);
        const targetIdx = keys.indexOf(targetKey);
        if (fromIdx === -1 || targetIdx === -1) return;
        keys.splice(fromIdx, 1);
        let insertIdx = keys.indexOf(targetKey);
        if (fromIdx < targetIdx) insertIdx += 1;
        keys.splice(insertIdx, 0, sourceKey);
        setLegendZOrder(keys);
    };

    // Drag handles only make sense where the map draw order can follow the
    // legend: single-dataset discrete modes with more than one entry. Touch
    // devices don't fire HTML5 drag events, so hide the handles there.
    const canReorder =
        !isMobileLandscape && !groupByDataset && legendMap.size > 1;

    const renderDragHandle = (key: string) =>
        canReorder ? (
            <span
                className={styles.dragHandle}
                draggable
                onDragStart={handleDragStart(key)}
                onDragEnd={handleDragEnd}
                title="Drag to reorder — the top entry draws on top of the map"
                aria-label="Drag to reorder draw order"
            >
                <span className={styles.dragHandleBar} />
                <span className={styles.dragHandleBar} />
                <span className={styles.dragHandleBar} />
            </span>
        ) : null;

    const rowDragClass = (key: string) =>
        `${canReorder ? styles.reorderable : ''} ${
            draggedKey === key ? styles.dragSource : ''
        } ${dragOverKey === key && draggedKey !== key ? styles.dragOverRow : ''}`;

    // Topic Management store
    const {
        newUserTopic,
        setNewUserTopic,
        pendingNewUserTopics,
        pendingDeletedUserTopics,
        sendClusterListUpdate,
        sendKMeansUpdate,
        kValue,
        setKValue,
        addToClusterList,
        removeFromClusterList,
        addPendingNewUserTopic,
        addPendingDeletedUserTopic,
        clearNewUserTopic,
        clearAllPendingTopics,
    } = useTopicManagementStore();

    // Build color-by options from metadata
    const colorByOptions = useMemo(() => {
        const options: { value: string; label: string; type: ColorByFieldType }[] = [
            { value: 'cluster', label: 'Cluster', type: null },
            { value: 'group', label: IS_MIRROR ? 'Platform' : 'Group', type: null },
        ];
        if (metadata && metadata.length > 0) {
            metadata.forEach((field: any) => {
                const fieldType: ColorByFieldType = field.is_numeric ? 'continuous' : 'discrete';
                options.push({
                    value: field.name,
                    label: field.name,
                    type: fieldType,
                });
            });
        }
        return options;
    }, [metadata]);

    // Build size-by options from metadata
    const sizeByOptions = useMemo(() => {
        const options: { value: string; label: string; type: ColorByFieldType }[] = [
            { value: 'none', label: 'None', type: null },
        ];
        if (metadata && metadata.length > 0) {
            metadata.forEach((field: any) => {
                const fieldType: ColorByFieldType = field.is_numeric ? 'continuous' : 'discrete';
                options.push({
                    value: field.name,
                    label: field.name,
                    type: fieldType,
                });
            });
        }
        return options;
    }, [metadata]);

    const handleColorByChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
        const value = e.target.value;
        const option = colorByOptions.find((o) => o.value === value);
        setColorByField(value, option?.type ?? null);
    };

    const handleSizeByChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
        const value = e.target.value;
        const option = sizeByOptions.find((o) => o.value === value);
        setSizeByField(value, option?.type ?? null);
    };

    // Active sub-range for the color scale (handles).
    // Falls back to the actual data extents when the user hasn't moved either
    // handle yet, so the slider is a no-op on first render.
    const activeColorRange = useMemo(() => {
        if (!continuousRange) return null;
        const min = colorRangeOverride?.min ?? continuousRange.min;
        const max = colorRangeOverride?.max ?? continuousRange.max;
        // Clamp into data extents in case the data changed underneath the
        // override before the reset effect below ran.
        return {
            min: Math.max(continuousRange.min, Math.min(min, continuousRange.max)),
            max: Math.max(continuousRange.min, Math.min(max, continuousRange.max)),
        };
    }, [continuousRange, colorRangeOverride]);

    // Step granularity for the dual-handle slider — 1000 steps across the
    // data extents keeps drag interactions smooth without flooding React.
    const sliderStep = useMemo(() => {
        if (!continuousRange) return 0;
        const span = continuousRange.max - continuousRange.min;
        if (!isFinite(span) || span <= 0) return 0;
        return span / 1000;
    }, [continuousRange]);

    // Discard a stale override when the underlying data extents change (e.g.,
    // viewport switches between datasets or the metadata field reloads).
    const prevContinuousRangeRef = useRef<{ min: number; max: number } | null>(null);
    useEffect(() => {
        const prev = prevContinuousRangeRef.current;
        if (!continuousRange) {
            prevContinuousRangeRef.current = null;
            return;
        }
        if (
            prev &&
            (prev.min !== continuousRange.min || prev.max !== continuousRange.max) &&
            colorRangeOverride
        ) {
            setColorRangeOverride(null);
        }
        prevContinuousRangeRef.current = { min: continuousRange.min, max: continuousRange.max };
    }, [continuousRange, colorRangeOverride, setColorRangeOverride]);

    const handleColorRangeMinChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        if (!continuousRange) return;
        const val = Number(e.target.value);
        const max = activeColorRange?.max ?? continuousRange.max;
        // Reserve at least one step so the handles can't cross.
        const ceiling = max - (sliderStep || 0);
        setColorRangeOverride({ min: Math.min(val, ceiling), max });
    };

    const handleColorRangeMaxChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        if (!continuousRange) return;
        const val = Number(e.target.value);
        const min = activeColorRange?.min ?? continuousRange.min;
        const floor = min + (sliderStep || 0);
        setColorRangeOverride({ min, max: Math.max(val, floor) });
    };

    const handleColorRangeReset = () => {
        if (colorRangeOverride) setColorRangeOverride(null);
    };

    // Generate gradient CSS for continuous legend bar.
    // When the user has narrowed the range, the gradient stretches the full
    // palette between the two handles and shows the endpoint colors as flat
    // bands outside, so the bar matches what the points actually render as.
    const gradientStyle = useMemo(() => {
        if (!isContinuous || !continuousRange || !colorSchemes[selectedPalette]) return {};
        const interpolationFn = colorSchemes[selectedPalette];
        const { min: dataMin, max: dataMax } = continuousRange;
        const span = dataMax - dataMin || 1;
        const sMin = activeColorRange?.min ?? dataMin;
        const sMax = activeColorRange?.max ?? dataMax;
        const startPct = ((sMin - dataMin) / span) * 100;
        const endPct = ((sMax - dataMin) / span) * 100;
        const stops = 12;
        const segments: string[] = [];
        const leftColor = interpolationFn(0);
        const rightColor = interpolationFn(1);
        if (startPct > 0) {
            segments.push(`${leftColor} 0%`);
            segments.push(`${leftColor} ${startPct}%`);
        }
        const innerSpan = Math.max(endPct - startPct, 0);
        for (let i = 0; i <= stops; i++) {
            const t = i / stops;
            const pct = startPct + t * innerSpan;
            segments.push(`${interpolationFn(t)} ${pct}%`);
        }
        if (endPct < 100) {
            segments.push(`${rightColor} ${endPct}%`);
            segments.push(`${rightColor} 100%`);
        }
        return {
            background: `linear-gradient(to right, ${segments.join(', ')})`,
        };
    }, [isContinuous, continuousRange, colorSchemes, selectedPalette, activeColorRange]);

    const circleClick = (key: string | number) => {
        toggleSelectedGroup(key);
    };

    const handleShowAll = () => {
        setSelectedGroups(new Set<string | number>());
    };

    const handleHideAll = () => {
        if (groupByDataset && hybridLegendEntries.length > 0) {
            // For hybrid mode, collect all keys (dataset IDs + composite category keys)
            const allKeys = new Set<string | number>();
            hybridLegendEntries.forEach((entry) => {
                if (entry.isDatasetHeader) {
                    allKeys.add(entry.datasetId);
                } else {
                    allKeys.add(`${entry.datasetId}:${entry.category}`);
                }
            });
            setSelectedGroups(allKeys);
        } else if (useClusterTopic) {
            const allClusterTopics = new Set(Array.from(legendMap.keys()));
            setSelectedGroups(allClusterTopics);
        } else if (useClustering) {
            const allKMeansClusters = new Set(Array.from(legendMap.keys()));
            setSelectedGroups(allKMeansClusters);
        } else {
            setSelectedGroups(allGroupNames);
        }
    };

    const handleRemoveTopic = (key: string | number) => {
        if (useClusterTopic) {
            removeFromClusterList(key);
            addPendingDeletedUserTopic(key);
        }
    };

    const sanitizeTopic = (topic: string) => {
        return topic.toLowerCase().replace(/[^a-z0-9\s]/g, '');
        // TODO maybe check for duplicates
    };

    const handleAddTopic = (event: React.KeyboardEvent<HTMLInputElement>) => {
        if (event.key === 'Enter' && newUserTopic.trim() !== '') {
            const sanitizedTopic = sanitizeTopic(newUserTopic.trim());
            if (sanitizedTopic) {
                addToClusterList(sanitizedTopic);
                addPendingNewUserTopic(sanitizedTopic);
                clearNewUserTopic();
            }
        }
    };

    const handleRefresh = () => {
        sendClusterListUpdate();
        clearAllPendingTopics();
    };

    const handleKMeansUpdate = () => {
        sendKMeansUpdate(kValue);
    };

    // Is size-by active
    const isSizeByActive = sizeByField !== 'none' && sizeByFieldType !== null;
    const isSizeByContinuous = sizeByFieldType === 'continuous';

    // Size range indicator circles
    const SIZE_INDICATOR_STEPS = 4;
    const sizeIndicatorItems = useMemo(() => {
        if (!isSizeByActive || !sizeByData) return [];
        if (isSizeByContinuous && sizeByData.continuousRange) {
            const { min, max } = sizeByData.continuousRange;
            // Byte/size fields are unreadable as raw counts — show friendly,
            // order-of-magnitude units (KB/MB/GB). Other numeric fields keep
            // their plain value.
            const isByteField = /byte|size/i.test(sizeByField);
            return Array.from({ length: SIZE_INDICATOR_STEPS }, (_, i) => {
                const t = i / (SIZE_INDICATOR_STEPS - 1);
                const scale = 0.3 + 0.7 * t;
                const value = min + t * (max - min);
                const label = isByteField
                    ? formatBytes(value)
                    : Number.isInteger(value)
                      ? String(value)
                      : value.toFixed(1);
                return { scale, label };
            });
        } else if (sizeByData.uniqueDiscreteValues) {
            const count = sizeByData.uniqueDiscreteValues.length;
            return sizeByData.uniqueDiscreteValues.map((val, idx) => {
                const scale = count > 1 ? 0.3 + 0.7 * (idx / (count - 1)) : 1.0;
                return { scale, label: val };
            });
        }
        return [];
    }, [isSizeByActive, isSizeByContinuous, sizeByData, sizeByField]);

    return (
        <div
            ref={legendRef}
            className={styles.outerContainer}
            style={{ bottom: listViewSelected ? tableHeight + 80 : 80 }}
        >
            {/* Size By panel */}
            {sizeByOptions.length > 1 && (
                <div className={styles.sizeByWrapper}>
                    <div className={styles.innerContent}>
                        <div
                            className={`${styles.colorByRow} ${isMobileLandscape ? styles.collapsibleHeader : ''}`}
                            onClick={isMobileLandscape ? () => setSizeByCollapsed(!sizeByCollapsed) : undefined}
                        >
                            <label className={styles.colorByLabel}>Size by</label>
                            {(!isMobileLandscape || !sizeByCollapsed) && (
                                <select
                                    className={styles.colorBySelect}
                                    value={sizeByField}
                                    onChange={handleSizeByChange}
                                    onClick={(e) => e.stopPropagation()}
                                >
                                    {sizeByOptions.map((opt) => (
                                        <option key={opt.value} value={opt.value}>
                                            {opt.label}
                                        </option>
                                    ))}
                                </select>
                            )}
                            {isMobileLandscape && (
                                <span className={styles.collapseIcon}>
                                    {sizeByCollapsed ? <FaChevronDown size={8} /> : <FaChevronUp size={8} />}
                                </span>
                            )}
                        </div>
                        {(!isMobileLandscape || !sizeByCollapsed) && isSizeByActive && sizeIndicatorItems.length > 0 && (
                            <div className={styles.sizeIndicator}>
                                {sizeIndicatorItems.map((item, idx) => (
                                    <div key={idx} className={styles.sizeIndicatorItem}>
                                        <div
                                            className={styles.sizeCircle}
                                            style={{
                                                width: `${Math.round(6 + item.scale * 14)}px`,
                                                height: `${Math.round(6 + item.scale * 14)}px`,
                                            }}
                                        />
                                        <span className={styles.sizeLabel}>{item.label}</span>
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                </div>
            )}
            {/* Legend panel */}
            <div className={styles.wrapper} data-fs-surface="legend">
                <div className={styles.innerContent}>
                    {/* Color By dropdown */}
                    {colorByOptions.length > 1 && (
                        <div
                            className={`${styles.colorByRow} ${isMobileLandscape ? styles.collapsibleHeader : ''}`}
                            onClick={isMobileLandscape ? () => setColorByCollapsed(!colorByCollapsed) : undefined}
                        >
                            <label className={styles.colorByLabel}>Color by</label>
                            {(!isMobileLandscape || !colorByCollapsed) && (
                                <select
                                    className={styles.colorBySelect}
                                    value={colorByField}
                                    onChange={handleColorByChange}
                                    onClick={(e) => e.stopPropagation()}
                                >
                                    {colorByOptions.map((opt) => (
                                        <option key={opt.value} value={opt.value}>
                                            {opt.label}
                                        </option>
                                    ))}
                                </select>
                            )}
                            {isMobileLandscape && (
                                <span className={styles.collapseIcon}>
                                    {colorByCollapsed ? <FaChevronDown size={8} /> : <FaChevronUp size={8} />}
                                </span>
                            )}
                        </div>
                    )}

                    {(!isMobileLandscape || !colorByCollapsed) && !(isMetadataMode && isContinuous) && (
                        <div className={styles.selectAll}>
                            <button
                                className={styles.selectButton}
                                onClick={handleShowAll}
                            >
                                show all
                            </button>
                            <button
                                className={styles.selectButton}
                                onClick={handleHideAll}
                            >
                                hide all
                            </button>
                            {/* Search bar */}
                            <div className={styles.searchContainer}>
                                <FaSearch className={styles.searchIcon} />
                                <input
                                    type="text"
                                    className={styles.searchInput}
                                    placeholder="Search..."
                                    value={searchQuery}
                                    onChange={(e) => setSearchQuery(e.target.value)}
                                />
                                {searchQuery && (
                                    <CgCloseO
                                        className={styles.searchClear}
                                        onClick={() => setSearchQuery('')}
                                    />
                                )}
                            </div>
                        </div>
                    )}

                    {/* Continuous gradient bar with dual-handle range slider.
                        The handles let the user clamp the color scale to a
                        sub-range of the data — useful for unbalanced
                        distributions where most values cluster in a narrow
                        band of the palette. */}
                    {(!isMobileLandscape || !colorByCollapsed) && isMetadataMode && isContinuous && continuousRange && activeColorRange && (
                        <div className={styles.gradientContainer}>
                            <div className={styles.gradientBarWrapper}>
                                <div className={styles.gradientBar} style={gradientStyle} />
                                {continuousRange.max > continuousRange.min && sliderStep > 0 && (
                                    <div
                                        className={styles.rangeSlider}
                                        aria-label="Adjust color scale range"
                                    >
                                        <input
                                            type="range"
                                            min={continuousRange.min}
                                            max={continuousRange.max}
                                            step={sliderStep}
                                            value={activeColorRange.min}
                                            onChange={handleColorRangeMinChange}
                                            onDoubleClick={handleColorRangeReset}
                                            className={`${styles.rangeInput} ${styles.rangeInputMin}`}
                                            aria-label="Color scale minimum"
                                        />
                                        <input
                                            type="range"
                                            min={continuousRange.min}
                                            max={continuousRange.max}
                                            step={sliderStep}
                                            value={activeColorRange.max}
                                            onChange={handleColorRangeMaxChange}
                                            onDoubleClick={handleColorRangeReset}
                                            className={`${styles.rangeInput} ${styles.rangeInputMax}`}
                                            aria-label="Color scale maximum"
                                        />
                                    </div>
                                )}
                            </div>
                            <div className={styles.gradientLabels}>
                                <span title={String(activeColorRange.min)}>
                                    {formatRangeLabel(activeColorRange.min)}
                                </span>
                                {colorRangeOverride && (
                                    <button
                                        type="button"
                                        className={styles.rangeResetButton}
                                        onClick={handleColorRangeReset}
                                        title="Reset color range"
                                    >
                                        reset
                                    </button>
                                )}
                                <span title={String(activeColorRange.max)}>
                                    {formatRangeLabel(activeColorRange.max)}
                                </span>
                            </div>
                        </div>
                    )}

                    {/* Mirror: the handoff's legend caption, only while the dots
                        are coloured by platform (the "group" field there). */}
                    {IS_MIRROR && (!isMobileLandscape || !colorByCollapsed) && colorByField === 'group' && !groupByDataset && (
                        <div className={styles.legendCaption}>dot colour = platform</div>
                    )}

                    {/* Discrete legend entries (default or metadata discrete) */}
                    {(!isMobileLandscape || !colorByCollapsed) && !isMetadataMode && !groupByDataset &&
                        legendMap &&
                        legendMap.size > 1 &&
                        orderedLegendEntries
                            .filter(([key]) =>
                                legendEntryMatches(
                                    normalizedSearch,
                                    key,
                                    formatLegendKey(String(key))
                                )
                            )
                            .map(([key, val]) => {
                            const isSelected = selectedGroups.has(key);
                            const rgb = `rgb(${val[0]}, ${val[1]}, ${val[2]})`;
                            const circleColor = {
                                backgroundColor: isSelected
                                    ? 'transparent'
                                    : rgb,
                                border: `2px solid ${rgb}`,
                            };

                            const displayKey = formatLegendKey(String(key));
                            const keyStr = String(key);
                            const platformKey = IS_MIRROR ? PLATFORM_GROUP_KEYS[keyStr] : undefined;
                            return (
                                <div
                                    className={`${styles.element} ${rowDragClass(keyStr)}`}
                                    key={key}
                                    onDragOver={handleRowDragOver(keyStr)}
                                    onDrop={handleRowDrop(keyStr)}
                                >
                                    <div
                                        className={styles.circle}
                                        // `--dot` lets the brand sheet glow the
                                        // swatch in its own hue (inert elsewhere).
                                        style={{ ...circleColor, ['--dot' as string]: rgb } as React.CSSProperties}
                                        onClick={() => circleClick(key)}
                                    ></div>
                                    {platformKey && (
                                        <span className={styles.platformGlyph}>
                                            <PlatformGlyph id={platformKey} size={13} />
                                        </span>
                                    )}
                                    <span
                                        className={styles.truncatedText}
                                        title={displayKey}
                                    >
                                        {displayKey}
                                    </span>
                                    {allowTopicEditing && (
                                        <>
                                            <button
                                                className={styles.removeButton}
                                                onClick={() =>
                                                    handleRemoveTopic(key)
                                                }
                                            >
                                                x
                                            </button>
                                            {pendingDeletedUserTopics.has(
                                                key
                                            ) && (
                                                <span
                                                    className={
                                                        styles.pendingText
                                                    }
                                                >
                                                    (pending)
                                                </span>
                                            )}
                                        </>
                                    )}
                                    {renderDragHandle(keyStr)}
                                </div>
                            );
                        })}

                    {/* Mirror: the non-affiliation line under the platform rows. */}
                    {IS_MIRROR && (!isMobileLandscape || !colorByCollapsed) && colorByField === 'group' && !groupByDataset && (
                        <div className={styles.legendDisclaimer}>{PLATFORM_DISCLAIMER}</div>
                    )}

                    {/* Metadata discrete legend entries */}
                    {(!isMobileLandscape || !colorByCollapsed) && isMetadataMode && !isContinuous &&
                        legendMap &&
                        legendMap.size > 0 &&
                        orderedLegendEntries
                            .filter(([key]) => legendEntryMatches(normalizedSearch, key))
                            .map(([key, val]) => {
                            const isSelected = selectedGroups.has(key);
                            const rgb = `rgb(${val[0]}, ${val[1]}, ${val[2]})`;
                            const circleColor = {
                                backgroundColor: isSelected
                                    ? 'transparent'
                                    : rgb,
                                border: `2px solid ${rgb}`,
                            };

                            const keyStr = String(key);
                            return (
                                <div
                                    className={`${styles.element} ${rowDragClass(keyStr)}`}
                                    key={key}
                                    onDragOver={handleRowDragOver(keyStr)}
                                    onDrop={handleRowDrop(keyStr)}
                                >
                                    <div
                                        className={styles.circle}
                                        style={{ ...circleColor, ['--dot' as string]: rgb } as React.CSSProperties}
                                        onClick={() => circleClick(key)}
                                    ></div>
                                    <span
                                        className={styles.truncatedText}
                                        title={String(key)}
                                    >
                                        {key}
                                    </span>
                                    {renderDragHandle(keyStr)}
                                </div>
                            );
                        })}

                    {(!isMobileLandscape || !colorByCollapsed) && allowTopicEditing && Array.from(pendingNewUserTopics)
                        .filter((key) => legendEntryMatches(normalizedSearch, key))
                        .map((key) => (
                        <div className={styles.element} key={key}>
                            <div
                                className={styles.circle}
                                style={{
                                    backgroundColor: 'transparent',
                                    border: '1px solid var(--color-text)',
                                }}
                            ></div>
                            {key}
                            <button
                                className={styles.removeButton}
                                onClick={() => handleRemoveTopic(key)}
                            >
                                x
                            </button>
                            <span className={styles.pendingText}>
                                (pending)
                            </span>
                        </div>
                    ))}
                    {(!isMobileLandscape || !colorByCollapsed) && groupByDataset && !isMetadataMode &&
                        hybridLegendEntries.length > 0 &&
                        hybridLegendEntries
                            // A header matches on the dataset name; a category
                            // matches on its text or its parent dataset's name.
                            .filter((entry) =>
                                hybridEntryMatches(
                                    normalizedSearch,
                                    entry,
                                    idToName.get(entry.datasetId) || String(entry.datasetId)
                                )
                            )
                            .map((entry, index) => {
                                if (entry.isDatasetHeader) {
                                    // Dataset header - show with base color and dataset name
                                    const rgb = `rgb(${entry.color[0]}, ${entry.color[1]}, ${entry.color[2]})`;
                                    const isSelected = selectedGroups.has(entry.datasetId);
                                    const circleColor = {
                                        backgroundColor: isSelected ? 'transparent' : rgb,
                                        border: `2px solid ${rgb}`,
                                    };
                                    return (
                                        <div
                                            className={styles.datasetHeader}
                                            key={`dataset-${entry.datasetId}`}
                                            style={{ marginTop: index > 0 ? '8px' : '0' }}
                                        >
                                            <div
                                                className={styles.circle}
                                                style={circleColor}
                                                onClick={() => circleClick(entry.datasetId)}
                                            ></div>
                                            <span className={styles.truncatedText} title={idToName.get(entry.datasetId)}>
                                                {idToName.get(entry.datasetId) || `Dataset ${entry.datasetId}`}
                                            </span>
                                        </div>
                                    );
                                } else {
                                    // Category entry - show indented with category color
                                    const rgb = `rgb(${entry.color[0]}, ${entry.color[1]}, ${entry.color[2]})`;
                                    const key = `${entry.datasetId}:${entry.category}`;
                                    const isSelected = selectedGroups.has(key);
                                    const circleColor = {
                                        backgroundColor: isSelected ? 'transparent' : rgb,
                                        border: `2px solid ${rgb}`,
                                    };
                                    return (
                                        <div
                                            className={styles.categoryEntry}
                                            key={key}
                                        >
                                            <div
                                                className={styles.circle}
                                                style={circleColor}
                                                onClick={() => circleClick(key)}
                                            ></div>
                                            <span className={styles.truncatedText} title={entry.category}>
                                                {entry.category}
                                            </span>
                                        </div>
                                    );
                                }
                            })}
                    {(!isMobileLandscape || !colorByCollapsed) && allowTopicEditing && (
                        <div className={styles.addTopicBar}>
                            <div className={styles.addTopicContainer}>
                                <input
                                    type="text"
                                    value={newUserTopic}
                                    onChange={(e) =>
                                        setNewUserTopic(e.target.value)
                                    }
                                    onKeyDown={handleAddTopic}
                                    placeholder="add new topic"
                                    className={styles.addTopicInput}
                                />
                                <button
                                    className={styles.refreshButton}
                                    onClick={handleRefresh}
                                >
                                    update
                                </button>
                            </div>
                        </div>
                    )}
                    {(!isMobileLandscape || !colorByCollapsed) && useClustering && (
                        <div className={styles.addTopicBar}>
                            <div className={styles.addTopicContainer}>
                                <input
                                    type="number"
                                    value={kValue}
                                    onChange={(e) =>
                                        setKValue(Number(e.target.value))
                                    }
                                    placeholder="enter k value"
                                    className={styles.addTopicInput}
                                />
                                <button
                                    className={styles.refreshButton}
                                    onClick={handleKMeansUpdate}
                                >
                                    update
                                </button>
                            </div>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
};

export default Legend;

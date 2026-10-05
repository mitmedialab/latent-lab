import React, { useState, useEffect, useMemo, useCallback } from 'react';
import styles from './ListView.module.css';
import Data from '@/types/Data';
import FullData from '@/types/FullData';
import Column from '@/types/Column';

import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableContainer from '@mui/material/TableContainer';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import Tooltip from '@mui/material/Tooltip';

import { Checkbox } from '@mui/material';
import { LuFocus } from 'react-icons/lu';
import { FiMinusCircle } from 'react-icons/fi';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useTableViewStore } from '@/stores/useTableViewStore';
import { useMetadataMap } from '@/hooks/useMetadataMap';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useMetadataFiltersStore } from '@/stores/useMetadataFiltersStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { BASE_URL } from '@/constants';

interface ListViewProps {
    data: Data[];
    datasetId: number;
    setSidebarObject: (item: FullData) => void;
    metadata: any[];
}

const EXCLUDED_KEYS = new Set([
    'object_id',
    'dataset_id',
    'reducer_id',
    'datasetId',
    'color',
    'sizeScale',
    'image',
    'id',
]);

const CORE_COLUMNS = [
    'title',
    'group',
    'text',
    'date',
    'x',
    'y',
    'sisters',
    'cluster_topic',
    'cluster',
    'link',
];

function formatColumnLabel(name: string): string {
    return name
        .split('_')
        .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
        .join(' ');
}

function formatCellValue(key: string, value: any): React.ReactNode {
    if (value === null || value === undefined || value === '' || value === 'nan') {
        return '';
    }
    if (key === 'x' || key === 'y') {
        return typeof value === 'number' ? value.toFixed(3) : value;
    }
    if (key === 'text' && typeof value === 'string' && value.length > 100) {
        return value.slice(0, 100) + '...';
    }
    if (key === 'embedding' && Array.isArray(value)) {
        const preview = value.slice(0, 5).map((v: number) => v.toFixed(3)).join(', ');
        const label = `[${preview}, ...] (${value.length}d)`;
        return (
            <Tooltip title="Click to copy full vector" arrow>
                <span
                    style={{ fontFamily: 'monospace', fontSize: '0.75rem', cursor: 'pointer' }}
                    onClick={() => navigator.clipboard.writeText(JSON.stringify(value))}
                >
                    {label}
                </span>
            </Tooltip>
        );
    }
    return String(value);
}

const ListView = ({ data, datasetId, setSidebarObject, metadata }: ListViewProps) => {
    const metadataMap = useMetadataMap(metadata);
    const { columns, setColumns } = useTableViewStore();
    const {
        setSidebarOpen,
        tableHeight,
        setTableHeight,
        settingsSelected,
        qaSelected,
        workbenchOpen,
        comparativeDatasetPanelOpen,
        metadataFiltersPanelOpen,
        projectionTransformPanelOpen,
    } = useUIPanelStore();

    const anyToolbarPanelOpen = workbenchOpen || settingsSelected || qaSelected || comparativeDatasetPanelOpen || metadataFiltersPanelOpen || projectionTransformPanelOpen;

    const { objectsInList, removeObjectFromList, removeObjectsFromList, selectedGroups, selectedObjectIds } =
        useVisualizationSelectionStore();
    const { qaSearchResults, keywordMatchIds } = useSearchQAStore();
    const { filteredObjectIds: metadataFilteredIds } = useMetadataFiltersStore();
    const { useClusterTopic, useClustering } = useVisualizationConfigStore();
    const { displayedDatasetIds } = useVisualizationDataStore();
    const groupByDataset = displayedDatasetIds.length > 1;

    const [toggledRows, setToggledRows] = useState<Set<number>>(new Set());
    const [selectedRowId, setSelectedRowId] = useState<number | null>(null);
    const [embeddingsMap, setEmbeddingsMap] = useState<Map<number, number[]>>(new Map());

    const isManualSelection = objectsInList.size > 0;

    // Mirrors Visualization's isPointHidden logic for group/legend filtering
    const isPointHidden = useCallback((d: Data): boolean => {
        if (selectedGroups.size === 0) return false;

        if (groupByDataset) {
            if (selectedGroups.has(d.dataset_id)) return true;
            let category: string;
            if (useClusterTopic) {
                category = d.cluster_topic || '';
            } else if (useClustering) {
                category = String(d.cluster) || '';
            } else {
                category = d.group || '';
            }
            if (selectedGroups.has(`${d.dataset_id}:${category}`)) return true;
            return false;
        }

        if (useClusterTopic) {
            return selectedGroups.has(d.cluster_topic || '');
        } else if (useClustering) {
            return selectedGroups.has(String(d.cluster));
        } else {
            return selectedGroups.has(d.group);
        }
    }, [selectedGroups, groupByDataset, useClusterTopic, useClustering]);

    // Compute which data items are "active" (colored, not grayed out)
    // Mirrors the getFillColor priority chain from Visualization
    const filteredData = useMemo(() => {
        const qaIds = qaSearchResults?.top_object_ids;
        const hasQaResults = qaIds && qaIds.length > 0;
        const hasKeywordMatches = keywordMatchIds !== null;
        const hasManualSelection = objectsInList.size > 0;
        const isTopicSelected = selectedObjectIds.size > 0;

        // Priority: QA search OR keyword match OR manual selection → union of all
        if (hasQaResults || hasKeywordMatches || hasManualSelection) {
            const qaIdSet = new Set(qaIds || []);
            const keywordIdSet = new Set(keywordMatchIds || []);
            const listIdSet = new Set(Array.from(objectsInList).map(o => o.id));
            return data.filter(
                d =>
                    qaIdSet.has(d.object_id) ||
                    keywordIdSet.has(d.object_id) ||
                    listIdSet.has(d.object_id)
            );
        }

        // Otherwise: apply metadata, topic, and group filters (conjunction)
        return data.filter(d => {
            if (metadataFilteredIds !== null && !metadataFilteredIds.has(d.object_id)) {
                return false;
            }
            if (isTopicSelected && !selectedObjectIds.has(d.object_id)) {
                return false;
            }
            if (isPointHidden(d)) {
                return false;
            }
            return true;
        });
    }, [data, qaSearchResults, keywordMatchIds, objectsInList, metadataFilteredIds, selectedObjectIds, isPointHidden]);

    // Build merged rows from filteredData, enriched with FullData from objectsInList when available
    const mergedRows = useMemo(() => {
        const fullDataMap = new Map<number, FullData>();
        objectsInList.forEach(item => fullDataMap.set(item.id, item));

        return filteredData.map((d) => {
            const fullDataItem = fullDataMap.get(d.object_id);
            const meta = metadataMap.get(d.object_id);
            const embedding = embeddingsMap.get(d.object_id);

            const original: FullData = fullDataItem || {
                id: d.object_id,
                title: d.title,
                text: '',
                link: '',
                image: '',
                group: d.group,
                datasetId: d.dataset_id,
            };

            return {
                _original: original,
                object_id: d.object_id,
                x: d.x,
                y: d.y,
                date: d.date,
                sisters: d.sisters,
                cluster_topic: d.cluster_topic,
                cluster: d.cluster,
                title: fullDataItem?.title ?? d.title,
                group: fullDataItem?.group ?? d.group,
                text: fullDataItem ? (fullDataItem as any).text : undefined,
                link: fullDataItem ? (fullDataItem as any).link : undefined,
                ...meta,
                embedding: embedding ?? null,
            };
        });
    }, [filteredData, objectsInList, metadataMap, embeddingsMap]);

    // Fetch embeddings only for manually selected items (not auto-populated)
    useEffect(() => {
        const objectIds = Array.from(objectsInList).map((o) => o.id);
        if (objectIds.length === 0) {
            setEmbeddingsMap(new Map());
            return;
        }
        fetch(`${BASE_URL}/dataset/${datasetId}/object-embeddings?object_ids=${objectIds.join(',')}`, {
            credentials: 'include',
        })
            .then((res) => res.json())
            .then((data: Array<{ object_id: number; embedding: number[] }>) => {
                const map = new Map<number, number[]>();
                data.forEach((item) => map.set(item.object_id, item.embedding));
                setEmbeddingsMap(map);
            })
            .catch((err) => {
                console.error('Error fetching embeddings:', err);
            });
    }, [objectsInList, datasetId]);

    // Derive metadata column names
    const metadataColumns = useMemo(() => {
        if (metadataMap.size === 0) return [];
        const firstMeta = metadataMap.values().next().value;
        if (!firstMeta) return [];
        return Object.keys(firstMeta).filter(
            (key) => key !== 'object_id' && key !== 'dataset_id'
        );
    }, [metadataMap]);

    // Build column definitions from fixed core columns + dynamic metadata + embedding
    useEffect(() => {
        const predefinedColumns: Column[] = [
            { id: 'action', label: '', minWidth: isManualSelection ? '97.75px' : '40px' },
        ];

        // Core data columns — only include if at least one merged row has a non-empty value
        const coreDataColumns = CORE_COLUMNS.filter((key) =>
            mergedRows.some((row) => {
                const v = (row as any)[key];
                return v !== null && v !== undefined && v !== '' && v !== 'nan';
            })
        ).map((name) => ({
            id: name,
            label: formatColumnLabel(name),
            minWidth: '50px',
        }));

        // Dynamic metadata columns (those not already in CORE_COLUMNS)
        const dynamicMetaColumns = metadataColumns
            .filter((name) => !CORE_COLUMNS.includes(name) && !EXCLUDED_KEYS.has(name))
            .map((name) => ({
                id: name,
                label: formatColumnLabel(name),
                minWidth: '50px',
            }));

        // Embedding column
        const embeddingColumn: Column[] = embeddingsMap.size > 0
            ? [{ id: 'embedding', label: 'Embedding', minWidth: '150px' }]
            : [];

        setColumns([...predefinedColumns, ...coreDataColumns, ...dynamicMetaColumns, ...embeddingColumn]);
    }, [mergedRows, metadataColumns, embeddingsMap, setColumns, isManualSelection]);

    const selectionClick = (rowId: number) => {
        setToggledRows((prev) => {
            const newSet = new Set(prev);
            if (newSet.has(rowId)) {
                newSet.delete(rowId);
            } else {
                newSet.add(rowId);
            }
            return newSet;
        });
    };

    const infoClick = (row: FullData) => {
        if (selectedRowId === row.id) {
            setSidebarOpen(false);
            setSelectedRowId(null);
        } else {
            setSidebarObject(row);
            setSelectedRowId(row.id);
        }
    };

    const removeFromList = (row?: FullData) => {
        if (toggledRows.size === 0) {
            if (row) {
                removeObjectFromList(row);
            }
        } else {
            const objectsToRemove = Array.from(objectsInList).filter((item) =>
                toggledRows.has(item.id)
            );
            removeObjectsFromList(objectsToRemove);
            setToggledRows(new Set());
        }
    };

    const maxHeight = window.innerHeight * 0.5;

    const handleMouseDown = (e: React.MouseEvent) => {
        e.preventDefault();

        const startY = e.clientY;
        const startHeight = tableHeight;

        const handleMouseMove = (moveEvent: MouseEvent) => {
            const deltaY = startY - moveEvent.clientY;
            const newHeight = Math.max(150, startHeight + deltaY);
            setTableHeight(Math.min(newHeight, maxHeight));
        };

        const handleMouseUp = () => {
            document.removeEventListener('mousemove', handleMouseMove);
            document.removeEventListener('mouseup', handleMouseUp);
        };

        document.addEventListener('mousemove', handleMouseMove);
        document.addEventListener('mouseup', handleMouseUp);
    };

    return (
        <>
            <div
                className={`${styles.listViewContainer} ${anyToolbarPanelOpen ? styles.collapsed : ''}`}
                style={{ height: `${tableHeight}px` }}
            >
                <div className={styles.resizer} onMouseDown={handleMouseDown} />
                <TableContainer
                    style={{ overflow: 'scroll' }}
                    sx={{
                        maxHeight: tableHeight,
                        borderLeft: '1px solid var(--color-border-medium)',
                    }}
                >
                    <Table stickyHeader aria-label="sticky table" size="small">
                        <TableHead>
                            <TableRow>
                                {columns.map((column) => (
                                    <TableCell
                                        key={column.id}
                                        align={'center'}
                                        style={{
                                            minWidth: column.minWidth,
                                            width:
                                                column.id === 'action'
                                                    ? (isManualSelection ? '97.75px' : '40px')
                                                    : undefined,
                                        }}
                                        sx={{
                                            backgroundColor: 'var(--color-surface-secondary)',
                                            borderRight: '1px solid var(--color-border-medium)',
                                            borderTop: '1px solid var(--color-border-medium)',
                                            borderBottom: '1px solid var(--color-border-medium)',
                                            color: 'var(--color-text)',
                                            height: 40,
                                            padding: 0,
                                        }}
                                    >
                                        {column.label}
                                    </TableCell>
                                ))}
                            </TableRow>
                        </TableHead>
                        <TableBody>
                            {mergedRows.map((row) => {
                                const original = row._original;
                                const isItemSelected = toggledRows.has(row.object_id);
                                return (
                                    <TableRow hover tabIndex={-1} key={row.object_id}>
                                        {columns.map((column) => {
                                            if (column.id === 'action') {
                                                return (
                                                    <TableCell
                                                        key={column.id}
                                                        align={'center'}
                                                        sx={{
                                                            borderRight:
                                                                '1px solid var(--color-border-medium)',
                                                            backgroundColor:
                                                                isItemSelected
                                                                    ? 'var(--color-surface-secondary)'
                                                                    : 'var(--color-surface)',
                                                            color: 'var(--color-text)',
                                                            height: 40,
                                                            padding: 0,
                                                        }}
                                                    >
                                                        <div
                                                            className={
                                                                styles.newDiv
                                                            }
                                                        >
                                                            {isManualSelection && (
                                                                <Checkbox
                                                                    size="small"
                                                                    color="default"
                                                                    checked={isItemSelected}
                                                                    onClick={() =>
                                                                        selectionClick(
                                                                            row.object_id
                                                                        )
                                                                    }
                                                                    sx={{
                                                                        padding: 0,
                                                                    }}
                                                                />
                                                            )}
                                                            <button
                                                                className={`${styles.button} ${styles.infoButton}`}
                                                                onClick={() =>
                                                                    infoClick(
                                                                        original
                                                                    )
                                                                }
                                                            >
                                                                <LuFocus />
                                                            </button>
                                                            {isManualSelection && (
                                                                <button
                                                                    className={`${styles.button} ${styles.removeButton}`}
                                                                    onClick={() =>
                                                                        removeFromList(
                                                                            original
                                                                        )
                                                                    }
                                                                >
                                                                    <FiMinusCircle />
                                                                </button>
                                                            )}
                                                        </div>
                                                    </TableCell>
                                                );
                                            }
                                            const value = (row as any)[column.id];
                                            return (
                                                <TableCell
                                                    key={column.id}
                                                    align={'left'}
                                                    sx={{
                                                        borderRight:
                                                            '1px solid var(--color-border-medium)',
                                                        backgroundColor:
                                                            isItemSelected
                                                                ? 'var(--color-surface-secondary)'
                                                                : 'var(--color-surface)',
                                                        color: 'var(--color-text)',
                                                        height: 40,
                                                        padding: 1,
                                                    }}
                                                >
                                                    {formatCellValue(column.id, value)}
                                                </TableCell>
                                            );
                                        })}
                                    </TableRow>
                                );
                            })}
                        </TableBody>
                    </Table>
                </TableContainer>
            </div>
        </>
    );
};

export default ListView;

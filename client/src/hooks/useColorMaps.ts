import { useMemo } from 'react';
import Data from '@/types/Data';
import { arrayExtent } from '@/utils';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import {
    buildColorMap,
    buildDatasetColorMap,
    buildHybridDatasetColorMap,
    collectColorCategories,
    collectDatasetIds,
    collectHybridCategories,
    createMetadataColorMap,
    ColorCategoryState,
    DatasetIdState,
    HybridCategoryState,
} from '@/components/Visualization/utils/data';
import { useIncrementalFold } from '@/components/Visualization/utils/incremental';

export interface SizeByData {
    valueMap: Map<number, string | number>;
    fieldType: 'discrete' | 'continuous';
    continuousRange: { min: number; max: number } | null;
    uniqueDiscreteValues: string[] | null;
}

interface UseColorMapsReturn {
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    hybridColorMap: Map<string, Uint8Array>;
    datasetBaseColors: Map<number, Uint8Array>;
    datasetHues: Map<number, number>;
    metadataValueMap: Map<number, string | number> | undefined;
    metadataColorMap: Map<string, Uint8Array> | undefined;
    continuousRange: { min: number; max: number } | null;
    sizeByData: SizeByData | undefined;
}

export function useColorMaps(
    colorSchemes: Record<string, (t: number) => string>,
    metadata?: any[]
): UseColorMapsReturn {
    // Selectors, not whole-store subscriptions: this hook sits in the page
    // component, the Legend and the panels, and a whole-store subscription
    // re-rendered all of them on every write to either store (the map writes
    // activeHierarchyLevel / dataInView while the user pans and zooms).
    const selectedPalette = useVisualizationConfigStore((s) => s.selectedPalette);
    const useClusterTopic = useVisualizationConfigStore((s) => s.useClusterTopic);
    const useClustering = useVisualizationConfigStore((s) => s.useClustering);
    const colorByField = useVisualizationConfigStore((s) => s.colorByField);
    const colorByFieldType = useVisualizationConfigStore((s) => s.colorByFieldType);
    const colorRangeOverride = useVisualizationConfigStore((s) => s.colorRangeOverride);
    const sizeByField = useVisualizationConfigStore((s) => s.sizeByField);
    const sizeByFieldType = useVisualizationConfigStore((s) => s.sizeByFieldType);
    const dataPoints = useVisualizationDataStore((s) => s.dataPoints);

    // The three category scans below are incremental over a growing
    // dataPoints array (progressive loading appends) and yield the SAME
    // state object when a commit added no new category, so the maps built
    // from them keep their identity across commits — downstream,
    // createFormattedData only extends its previous output when its colour
    // maps are reference-equal.
    const colorCategories = useIncrementalFold<Data, ColorCategoryState>(
        dataPoints,
        [useClusterTopic, useClustering, colorByField],
        (prev, data, from) =>
            collectColorCategories(data, from, prev, useClusterTopic, useClustering, colorByField)
    );
    const colorMap = useMemo(
        () => buildColorMap(colorCategories, colorSchemes[selectedPalette], useClustering),
        [colorCategories, colorSchemes, selectedPalette, useClustering]
    );

    // Dataset colors are the fixed, legend-matching DATASET_BASE_COLORS (not the
    // selected category palette), so they no longer depend on selectedPalette.
    const datasetIds = useIncrementalFold<Data, DatasetIdState>(
        dataPoints,
        [],
        (prev, data, from) => collectDatasetIds(data, from, prev)
    );
    const datasetColorMap = useMemo(() => buildDatasetColorMap(datasetIds), [datasetIds]);

    // Create hybrid color map for multi-dataset comparison
    // Each dataset gets a distinct base color, categories within are shades of that color
    const hybridCategories = useIncrementalFold<Data, HybridCategoryState>(
        dataPoints,
        [useClusterTopic, useClustering, colorByField],
        (prev, data, from) =>
            collectHybridCategories(data, from, prev, useClusterTopic, useClustering, colorByField)
    );
    const hybridMaps = useMemo(
        () => buildHybridDatasetColorMap(hybridCategories),
        [hybridCategories]
    );

    // Build metadata value map when a metadata field is selected for color
    const metadataValueMap = useMemo(() => {
        if (!metadata || !colorByField || colorByField === 'group' || colorByField === 'cluster_topic' || colorByField === 'cluster') {
            return undefined;
        }
        const field = metadata.find((f: any) => f.name === colorByField);
        if (!field) return undefined;

        const map = new Map<number, string | number>();
        field.values.forEach((v: { object_id: number; value: string | number }) => {
            map.set(v.object_id, v.value);
        });
        return map;
    }, [metadata, colorByField]);

    // Build metadata color map
    const metadataColorResult = useMemo(() => {
        if (!metadataValueMap || !colorByFieldType) {
            return { colorMap: undefined, continuousRange: null };
        }
        const result = createMetadataColorMap(
            metadataValueMap,
            colorByFieldType,
            colorSchemes[selectedPalette],
            colorByFieldType === 'continuous' ? colorRangeOverride : null
        );
        return { colorMap: result.colorMap, continuousRange: result.continuousRange };
    }, [metadataValueMap, colorByFieldType, colorSchemes, selectedPalette, colorRangeOverride]);

    // Build size-by data when a metadata field is selected for size
    const sizeByData = useMemo((): SizeByData | undefined => {
        if (!metadata || !sizeByField || sizeByField === 'none' || !sizeByFieldType) {
            return undefined;
        }
        const field = metadata.find((f: any) => f.name === sizeByField);
        if (!field) return undefined;

        const valueMap = new Map<number, string | number>();
        field.values.forEach((v: { object_id: number; value: string | number }) => {
            valueMap.set(v.object_id, v.value);
        });

        if (sizeByFieldType === 'continuous') {
            const numericValues = Array.from(valueMap.values()).map(Number).filter((v) => !isNaN(v));
            // Single-pass extent — valueMap holds one entry per point (~800k),
            // which would overflow Math.min(...numericValues).
            const [min, max] = arrayExtent(numericValues);
            return { valueMap, fieldType: 'continuous', continuousRange: { min, max }, uniqueDiscreteValues: null };
        } else {
            const uniqueValues = Array.from(new Set(Array.from(valueMap.values()).map(String)));
            return { valueMap, fieldType: 'discrete', continuousRange: null, uniqueDiscreteValues: uniqueValues };
        }
    }, [metadata, sizeByField, sizeByFieldType]);

    return {
        colorMap,
        datasetColorMap,
        hybridColorMap: hybridMaps.colorMap,
        datasetBaseColors: hybridMaps.datasetBaseColors,
        datasetHues: hybridMaps.datasetHues,
        metadataValueMap,
        metadataColorMap: metadataColorResult.colorMap,
        continuousRange: metadataColorResult.continuousRange,
        sizeByData,
    };
}

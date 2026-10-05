import { LinearInterpolator } from '@deck.gl/core';
import { rgb, hsl } from 'd3-color';
import { interpolateRainbow } from 'd3-scale-chromatic';

import FormattedData from '../types/FormattedData';
import ViewState from '../types/ViewState';

import { BASE_URL } from '@/constants';
import Data from '@/types/Data';
import FullData from '@/types/FullData';
import GeneratedIdea from '@/types/GeneratedIdea';
import { arrayExtent } from '@/utils';
import { TimelineMode } from '@/utils/timeline';
import { ClusteringViewMethod } from '@/stores/useVisualizationConfigStore';
import ClusterLabel from '@/types/ClusterLabel';
import { OUTLIER_KEY } from './topics';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { PLATFORM_GROUP_COLORS } from '@/lib/brand/mirror/cloud';

// HDBSCAN noise points get a stable muted-gray color and a dedicated legend
// entry. NOISE_LABEL is also the user-visible name in the legend; NOISE_KEYS
// are the colorMap keys we look up under (covers both Color By = Cluster,
// where the field stringifies to "-1", and Color By = Cluster Topic / Group,
// where noise items have no topic and we resolve via the explicit "noise" key).
export const NOISE_COLOR: Uint8Array = Uint8Array.from([156, 163, 175]); // tailwind gray-400
export const NOISE_LABEL = 'noise';
const NOISE_CLUSTER_KEY = '-1';

// Neutral gray for a point that has NO value for the field currently being
// colored by. In a multi-dataset overlay the metadata of the comparison
// datasets is not loaded (only the target's is), so their points have no
// metadata value; rather than render them as the black `noColor` sentinel they
// get this "no value" gray, which reads as spatial context. Distinct from
// NOISE_COLOR so the two never imply each other. tailwind gray-300.
export const NO_VALUE_COLOR: Uint8Array = Uint8Array.from([209, 213, 219]);

// Overview placeholders (Data.placeholder) are drawn before their real point
// has streamed in. They have no category of their own unless the server
// shipped overview_clusters, and even then the colour map (built from the
// points in the store) may not know that category yet — so they need a
// colour that reads as "loading", never the black sentinel the old miss
// path produced (the "black dots" of the first paint). Theme-aware: a
// light grey on light backgrounds, a dim grey on dark ones.
export const PLACEHOLDER_COLOR_LIGHT: Uint8Array = Uint8Array.from([196, 200, 206]); // ~tailwind gray-350
export const PLACEHOLDER_COLOR_DARK: Uint8Array = Uint8Array.from([96, 101, 110]); // ~tailwind gray-550
export const placeholderColor = (theme?: string): Uint8Array =>
    theme === 'dark' ? PLACEHOLDER_COLOR_DARK : PLACEHOLDER_COLOR_LIGHT;

/**
 * Map the active clustering fields based on the view method.
 * When HDBSCAN is selected, `cluster_topic` reads from `hdbscan_cluster_topic`
 * and `cluster` reads from `hdbscan_cluster`.
 * When K-Means is selected, `cluster_topic` reads from `kmeans_cluster_topic`
 * and `cluster` stays as is (already kmeans).
 * When group is selected, these fields are left as-is (legacy behavior).
 */
export function mapClusterFields(data: Data[], method: ClusteringViewMethod): Data[] {
    if (method === 'hdbscan') {
        return data.map((item) => ({
            ...item,
            cluster_topic: item.hdbscan_cluster_topic || item.cluster_topic,
            cluster: item.hdbscan_cluster ?? item.cluster,
        }));
    }
    if (method === 'kmeans') {
        return data.map((item) => ({
            ...item,
            cluster_topic: item.kmeans_cluster_topic || item.cluster_topic,
            // cluster field already is kmeans_cluster from API
        }));
    }
    return data;
}

// Convert a D3 color string to a Uint8Array
export const d3ColorToRgbArray = (color: string): Uint8Array => {
    const { r, g, b } = rgb(color);
    return Uint8Array.from([r, g, b]);
};

// Predefined palette of visually distinct base colors for datasets
// These are carefully chosen to be easily distinguishable
const DATASET_BASE_COLORS: [number, number, number][] = [
    [59, 130, 246],   // Blue (#3B82F6)
    [239, 68, 68],    // Red (#EF4444)
    [34, 197, 94],    // Green (#22C55E)
    [168, 85, 247],   // Purple (#A855F7)
    [249, 115, 22],   // Orange (#F97316)
    [236, 72, 153],   // Pink (#EC4899)
    [20, 184, 166],   // Teal (#14B8A6)
    [234, 179, 8],    // Yellow (#EAB308)
    [99, 102, 241],   // Indigo (#6366F1)
    [132, 204, 22],   // Lime (#84CC16)
];

// Create a shade of a base color by adjusting lightness
// factor: 0 = original, positive = lighter, negative = darker
const createShade = (baseColor: [number, number, number], factor: number): Uint8Array => {
    const baseRgb = rgb(baseColor[0], baseColor[1], baseColor[2]);
    const baseHsl = hsl(baseRgb);

    // Adjust lightness: factor ranges from -0.5 to +0.5
    // Clamp to valid lightness range (0.2 to 0.8)
    const newLightness = Math.max(0.25, Math.min(0.75, baseHsl.l + factor));

    const newColor = hsl(baseHsl.h, baseHsl.s, newLightness);
    const newRgb = rgb(newColor);

    return Uint8Array.from([
        Math.round(newRgb.r),
        Math.round(newRgb.g),
        Math.round(newRgb.b)
    ]);
};

// Canonical "which discrete category does this point belong to" resolver for
// the Group / Cluster Topic / Cluster color-by modes. Kept in ONE place so
// every color path buckets a point identically:
//   - createColorMap / createHybridDatasetColorMap (build the color + legend maps)
//   - createFormattedData (the per-point dot color)
//   - isPointHidden (legend show/hide selection)
// Previously the hybrid (multi-dataset overlay) paths branched only on
// useClusterTopic/useClustering and ignored colorByField, while the dot path
// checked colorByField first. So "Color By = Group" while the clustering
// method was still HDBSCAN made the legend bucket by cluster_topic but the
// dots bucket by group — every hybrid key missed and the dots fell back to the
// dataset palette (a different palette than the legend), i.e. the legend
// colors were divorced from the on-screen colors.
//
// Metadata color-by is a separate global value→color scale (not a per-dataset
// shade), so it is intentionally NOT handled here — callers resolve metadata
// mode before reaching this helper.
export const resolveDiscreteCategory = (
    item: { group?: string; cluster_topic?: string; cluster?: number | null },
    colorByField: string,
    useClusterTopic: boolean,
    useClustering: boolean
): string => {
    if (colorByField === 'group') return item.group ?? '';
    if (useClusterTopic) return item.cluster_topic ?? '';
    if (useClustering) return String(item.cluster ?? '');
    return item.group ?? '';
};

// ---------------------------------------------------------------------------
// Category collection for the colour maps.
//
// Each colour map is "collect the distinct categories (in first-appearance
// order) → assign colours". The collectors below take a previous state and a
// resume index so useColorMaps can process only the rows a progressive-load
// commit appended, and they return the SAME state object when nothing new
// appeared — the signal that the map itself can be reused (a reference-
// stable colour map is what lets createFormattedData extend its previous
// output instead of recolouring every point on every commit).
// ---------------------------------------------------------------------------

export interface HybridCategoryState {
    // datasetId → categories in first-appearance order (within that dataset)
    categories: Map<number, string[]>;
    seen: Map<number, Set<string>>;
}

export const collectHybridCategories = (
    data: readonly Data[],
    from: number,
    prev: HybridCategoryState | null,
    useClusterTopic: boolean,
    useClustering: boolean,
    colorByField: string = 'cluster'
): HybridCategoryState => {
    const state: HybridCategoryState = prev ?? { categories: new Map(), seen: new Map() };
    let changed = prev === null;
    for (let i = from; i < data.length; i++) {
        const item = data[i];
        // Derive categories with the SAME logic the dots use
        // (resolveDiscreteCategory), so the legend keys always match the keys
        // createFormattedData looks up — including when colorByField === 'group'
        // but the clustering method is still HDBSCAN/K-Means.
        const category = resolveDiscreteCategory(item, colorByField, useClusterTopic, useClustering);
        let seen = state.seen.get(item.dataset_id);
        if (!seen) {
            seen = new Set();
            state.seen.set(item.dataset_id, seen);
            state.categories.set(item.dataset_id, []);
            changed = true;
        }
        if (!seen.has(category)) {
            seen.add(category);
            state.categories.get(item.dataset_id)!.push(category);
            changed = true;
        }
    }
    return changed ? { ...state } : state;
};

export const buildHybridDatasetColorMap = (
    state: HybridCategoryState
): {
    colorMap: Map<string, Uint8Array>;
    datasetBaseColors: Map<number, Uint8Array>;
    datasetHues: Map<number, number>;
} => {
    const datasetIds = Array.from(state.categories.keys()).sort((a, b) => a - b);

    // Assign each dataset a base color from our palette
    const datasetHues = new Map<number, number>(); // Keep for compatibility (stores index)
    const datasetBaseColors = new Map<number, Uint8Array>();

    datasetIds.forEach((datasetId, index) => {
        const colorIndex = index % DATASET_BASE_COLORS.length;
        const baseColor = DATASET_BASE_COLORS[colorIndex];
        datasetHues.set(datasetId, colorIndex); // Store index for reference
        datasetBaseColors.set(datasetId, Uint8Array.from(baseColor));
    });

    // Create color map with dataset-prefixed keys
    // Key format: "datasetId:category" to ensure uniqueness across datasets
    const colorMap = new Map<string, Uint8Array>();

    datasetIds.forEach((datasetId) => {
        const colorIndex = datasetHues.get(datasetId)!;
        const baseColor = DATASET_BASE_COLORS[colorIndex % DATASET_BASE_COLORS.length];
        const categories = state.categories.get(datasetId) || [];
        const numCategories = Math.max(categories.length, 1);

        categories.forEach((category, index) => {
            // Create shades: distribute from darker (-0.2) to lighter (+0.2)
            // This keeps all shades recognizable as the same base color
            const shadeFactor = numCategories > 1
                ? -0.2 + (index / (numCategories - 1)) * 0.4
                : 0; // If only one category, use base color

            const key = `${datasetId}:${category}`;
            colorMap.set(key, createShade(baseColor, shadeFactor));
        });
    });

    return { colorMap, datasetBaseColors, datasetHues };
};

// Create a hybrid color map for multi-dataset comparison
// Each dataset gets a distinct base color, categories within are shades of that color
export const createHybridDatasetColorMap = (
    data: Data[],
    useClusterTopic: boolean,
    useClustering: boolean,
    colorByField: string = 'cluster'
): {
    colorMap: Map<string, Uint8Array>;
    datasetBaseColors: Map<number, Uint8Array>;
    datasetHues: Map<number, number>;
} =>
    buildHybridDatasetColorMap(
        collectHybridCategories(data, 0, null, useClusterTopic, useClustering, colorByField)
    );

// Create a color map for metadata field values
// For discrete fields: assigns distinct palette colors per unique value
// For continuous fields: normalizes values to [0,1] and uses interpolation.
// When `colorRangeOverride` is provided, the [0,1] mapping spans that
// sub-range instead of the data extents (values outside clamp to the
// endpoint colors) — used by the legend slider to focus colors on a
// narrow band of an unbalanced distribution.
export const createMetadataColorMap = (
    metadataValueMap: Map<number, string | number>,
    fieldType: 'discrete' | 'continuous',
    interpolationFn: (t: number) => string,
    colorRangeOverride?: { min: number; max: number } | null
): { colorMap: Map<string, Uint8Array>; continuousRange: { min: number; max: number } | null } => {
    const colorMap = new Map<string, Uint8Array>();

    if (fieldType === 'discrete') {
        const uniqueValues = Array.from(new Set(metadataValueMap.values())).map(String);
        const colorCount = uniqueValues.length;
        uniqueValues.forEach((val, i) => {
            const color = interpolationFn(i / colorCount);
            colorMap.set(val, d3ColorToRgbArray(color));
        });
        return { colorMap, continuousRange: null };
    } else {
        // Continuous: normalize to [0,1]
        const numericValues = Array.from(metadataValueMap.values()).map(Number).filter((v) => !isNaN(v));
        if (numericValues.length === 0) return { colorMap, continuousRange: null };

        // Single-pass extent — numericValues can hold one entry per point
        // (~800k), which would overflow Math.min(...numericValues).
        const [dataMin, dataMax] = arrayExtent(numericValues);

        const scaleMin = colorRangeOverride?.min ?? dataMin;
        const scaleMax = colorRangeOverride?.max ?? dataMax;
        const scaleRange = scaleMax - scaleMin || 1;

        // Create color entries for each unique numeric value
        const uniqueValues = Array.from(new Set(numericValues));
        uniqueValues.forEach((val) => {
            let t = (val - scaleMin) / scaleRange;
            if (t < 0) t = 0;
            else if (t > 1) t = 1;
            const color = interpolationFn(t);
            colorMap.set(String(val), d3ColorToRgbArray(color));
        });

        // Always report the actual data extents so the legend slider
        // knows its outer bounds.
        return { colorMap, continuousRange: { min: dataMin, max: dataMax } };
    }
};

export interface ColorCategoryState {
    // Distinct category keys in first-appearance order — the palette is
    // spread over this order, so it must be the same order a from-scratch
    // scan would produce (it is: appends only ever add to the end).
    categories: string[];
    seen: Set<string>;
    // HDBSCAN noise seen (cluster id -1): pins the "noise" legend entry.
    hasNoise: boolean;
}

export const collectColorCategories = (
    data: readonly Data[],
    from: number,
    prev: ColorCategoryState | null,
    useClusterTopic: boolean,
    useClustering: boolean,
    colorByField: string = 'cluster'
): ColorCategoryState => {
    const state: ColorCategoryState = prev ?? { categories: [], seen: new Set(), hasNoise: false };
    let changed = prev === null;
    for (let i = from; i < data.length; i++) {
        const item = data[i];
        // Detect HDBSCAN noise (cluster id -1, no cluster topic) so we can pin
        // those points to a muted gray and surface them as a "noise" legend entry.
        if (!state.hasNoise && (item.cluster === -1 || item.hdbscan_cluster === -1)) {
            state.hasNoise = true;
            changed = true;
        }
        let category: string | undefined;
        if (colorByField === 'group') {
            // When "Group" is selected in legend, always color by file group
            category = item.group;
        } else if (useClustering) {
            // Exclude the noise key from the palette cycle so noise doesn't steal
            // a color slot — it is added back explicitly as gray by the builder.
            const s = String(item.cluster);
            if (!s || s === NOISE_CLUSTER_KEY) continue;
            category = s;
        } else if (useClusterTopic) {
            if (!item.cluster_topic) continue;
            category = item.cluster_topic;
        } else {
            category = item.group;
        }
        // `group` may be undefined on legacy rows; a Set keys it like the
        // original Array.from(new Set(...)) did.
        if (!state.seen.has(category as string)) {
            state.seen.add(category as string);
            state.categories.push(category as string);
            changed = true;
        }
    }
    return changed ? { ...state } : state;
};

export const buildColorMap = (
    state: ColorCategoryState,
    interpolationFn: (t: number) => string,
    useClustering: boolean
) => {
    const { categories, hasNoise } = state;
    const colorMap = new Map<string, Uint8Array>();
    const colorCount = categories.length;

    categories.forEach((category, i) => {
        const color = interpolationFn(i / colorCount);
        colorMap.set(category, d3ColorToRgbArray(color));
    });

    // Pin noise to gray under both keys so the lookup in createFormattedData
    // resolves regardless of which Color By field is active.
    if (hasNoise) {
        if (useClustering) {
            colorMap.set(NOISE_CLUSTER_KEY, NOISE_COLOR);
        } else {
            // Cluster Topic / Group modes: items missing a topic fall back to
            // this explicit "noise" key in createFormattedData.
            colorMap.set(NOISE_LABEL, NOISE_COLOR);
        }
    }

    // Algorithmic Mirror (ADR-074): the social-media merge writes each row's
    // platform into `group`, so group colouring IS "dot colour = platform".
    // Pin the three platforms to the handoff's separable hues whenever they
    // are categories here; any other group keeps its palette colour.
    if (ACTIVE_BRAND.slug === 'mirror') {
        for (const [platform, hex] of Object.entries(PLATFORM_GROUP_COLORS)) {
            if (colorMap.has(platform)) colorMap.set(platform, d3ColorToRgbArray(hex));
        }
    }

    return colorMap;
};

export const createColorMap = (
    data: Data[],
    useClusterTopic: boolean,
    useClustering: boolean,
    interpolationFn: (t: number) => string,
    colorByField: string = 'cluster'
) =>
    buildColorMap(
        collectColorCategories(data, 0, null, useClusterTopic, useClustering, colorByField),
        interpolationFn,
        useClustering
    );

// Dataset-level color for the multi-dataset overlay. Must use the SAME palette
// and ordering as createHybridDatasetColorMap's datasetBaseColors so every
// surface that shows "a dataset's color" agrees with the legend: the legend
// header, the map's dataset-level fallback, and the selection-panel / sidebar /
// sisters dataset swatches all resolve a datasetId to the identical color.
// Previously this used the selected *category* palette (e.g. Rainbow) in
// insertion order — a palette that no legend ever renders — so those swatches
// showed unrelated hues (purple/green) while the legend showed blue/red.
export interface DatasetIdState {
    ids: Set<number>;
}

export const collectDatasetIds = (
    data: readonly Data[],
    from: number,
    prev: DatasetIdState | null
): DatasetIdState => {
    const state: DatasetIdState = prev ?? { ids: new Set() };
    let changed = prev === null;
    for (let i = from; i < data.length; i++) {
        const id = data[i].dataset_id;
        if (!state.ids.has(id)) {
            state.ids.add(id);
            changed = true;
        }
    }
    return changed ? { ...state } : state;
};

export const buildDatasetColorMap = (state: DatasetIdState) => {
    const datasetIds = Array.from(state.ids).sort((a, b) => a - b);
    const colorMap = new Map<number, Uint8Array>();

    datasetIds.forEach((datasetId, index) => {
        const baseColor = DATASET_BASE_COLORS[index % DATASET_BASE_COLORS.length];
        colorMap.set(datasetId, Uint8Array.from(baseColor));
    });

    return colorMap;
};

export const createDatasetColorMap = (data: Data[]) =>
    buildDatasetColorMap(collectDatasetIds(data, 0, null));

export const createLegendMap = (
    _data: FormattedData[],
    colorMap: Map<string, Uint8Array>,
    _useClusterTopic: boolean,
    _useClustering: boolean
) => {
    // Use the full colorMap (built from ALL data points) so the legend
    // always shows every category regardless of viewport position.
    return new Map(colorMap);
};

export const createDatasetLegendMap = (
    _data: FormattedData[],
    colorMap: Map<number, Uint8Array>
) => {
    // Use the full colorMap so all datasets appear in the legend
    // regardless of viewport position.
    return new Map(colorMap);
};

// Create a hybrid legend map for multi-dataset comparison
// Returns entries organized by dataset with their group colors
export interface HybridLegendEntry {
    datasetId: number;
    category: string;
    color: Uint8Array;
    isDatasetHeader: boolean;
}

export const createHybridLegendMap = (
    _data: FormattedData[],
    hybridColorMap: Map<string, Uint8Array>,
    datasetBaseColors: Map<number, Uint8Array>,
    _useClusterTopic: boolean,
    _useClustering: boolean
): HybridLegendEntry[] => {
    // Build legend from the full hybridColorMap so all categories appear
    // regardless of viewport position.
    const legendEntries: HybridLegendEntry[] = [];

    // Collect all dataset:category pairs from the hybrid color map
    const datasetCategories = new Map<number, string[]>();
    hybridColorMap.forEach((_color, key) => {
        const colonIdx = key.indexOf(':');
        if (colonIdx === -1) return;
        const datasetId = Number(key.slice(0, colonIdx));
        const category = key.slice(colonIdx + 1);
        if (!datasetCategories.has(datasetId)) {
            datasetCategories.set(datasetId, []);
        }
        datasetCategories.get(datasetId)!.push(category);
    });

    const sortedDatasetIds = Array.from(datasetCategories.keys()).sort((a, b) => a - b);

    sortedDatasetIds.forEach((datasetId) => {
        const baseColor = datasetBaseColors.get(datasetId) || new Uint8Array([0, 0, 0]);
        legendEntries.push({
            datasetId,
            category: '',
            color: baseColor,
            isDatasetHeader: true,
        });

        const categories = datasetCategories.get(datasetId) || [];
        categories.forEach((category) => {
            const key = `${datasetId}:${category}`;
            const color = hybridColorMap.get(key) || new Uint8Array([0, 0, 0]);
            legendEntries.push({
                datasetId,
                category,
                color,
                isDatasetHeader: false,
            });
        });
    });

    return legendEntries;
};

// Create a legend map for metadata-based coloring (discrete fields only)
export const createMetadataLegendMap = (
    metadataColorMap: Map<string, Uint8Array>
): Map<string, Uint8Array> => {
    // The metadata color map already maps value → color, so just return it
    return new Map(metadataColorMap);
};

export const getXAndYCenter = (data: Data[] | FormattedData[]) => {
    const dataLength = data.length;
    let xSum = 0;
    let ySum = 0;

    for (let i = 0; i < dataLength; i++) {
        xSum += data[i].x;
        ySum += data[i].y;
    }

    const XCenter = xSum / dataLength;
    const YCenter = ySum / dataLength;
    return { XCenter, YCenter };
};

//
export const getLapJVCenter = (data: Data[]) => {
    const dataLength = data.length;
    // center of the n x n grid is n/2 x n/2
    const newXCenter = Math.ceil(Math.sqrt(dataLength) / 2);
    const newYCenter = Math.ceil(Math.sqrt(dataLength) / 2);
    return {
        lapJVCenterX: newXCenter,
        lapJVCenterY: newYCenter,
    };
};

export const createFormattedData = (
    data: Data[],
    colorMap: Map<string, Uint8Array>,
    datasetColorMap: Map<number, Uint8Array>,
    transformX: (x: number) => number,
    transformY: (y: number) => number,
    maxDate: number,
    groupByDataset: boolean,
    generatedProjects: Array<GeneratedIdea> = [],
    useClusterTopic: boolean,
    useClustering: boolean,
    hybridColorMap?: Map<string, Uint8Array>,
    metadataValueMap?: Map<number, string | number>,
    metadataColorMap?: Map<string, Uint8Array>,
    sizeByValueMap?: Map<number, string | number>,
    sizeByRange?: { min: number; max: number } | null,
    sizeByDiscreteValues?: string[] | null,
    theme?: string,
    colorByField: string = 'cluster',
    timelineMode: TimelineMode = 'date',
    // ADR-075: object_id → slider value for a viewer-selected timeline
    // field. When present it wins over the built-in date / id paths.
    timelineValueMap: Map<number, number> | null = null
) => {
    const formattedData: FormattedData[] = [];
    const loadingColor = placeholderColor(theme);

    data.forEach((item) => {
        let color;
        // A point whose category resolves to nothing in the active colour
        // map: an overview placeholder takes the "loading" colour; a real
        // point with a missing/unknown value takes the neutral no-value
        // grey. Neither is ever black (invisible on dark, alarming on
        // light) — the old [0,0,0] sentinel was only ever a miss.
        const noColor = item.placeholder ? loadingColor : NO_VALUE_COLOR;
        if (item.placeholder && metadataValueMap && metadataColorMap) {
            // Placeholders carry the reduced-object id, not an object_id,
            // so there is no metadata to look up for them.
            color = loadingColor;
        } else if (metadataValueMap && metadataColorMap) {
            // Metadata-based coloring: look up object_id → value → color.
            const val = metadataValueMap.get(item.object_id);
            if (val !== undefined) {
                color = metadataColorMap.get(String(val)) || noColor;
            } else if (groupByDataset) {
                // Overlay: the comparison datasets' metadata is not loaded, so
                // their points have no value for this field. Render them in a
                // neutral "no value" gray (spatial context) instead of the
                // black noColor sentinel.
                color = NO_VALUE_COLOR;
            } else {
                color = noColor;
            }
        } else if (groupByDataset && hybridColorMap) {
            // Use hybrid color map: dataset base color + category shade variation.
            // resolveDiscreteCategory buckets the point exactly as
            // createHybridDatasetColorMap did when it built the map, so the key
            // resolves instead of falling back to a different palette.
            const category = resolveDiscreteCategory(
                item,
                colorByField,
                useClusterTopic,
                useClustering
            );
            const key = `${item.dataset_id}:${category}`;
            // datasetColorMap now uses the same DATASET_BASE_COLORS palette the
            // legend header uses, so even on a miss the dot matches the legend
            // at the dataset level.
            color =
                hybridColorMap.get(key) ||
                datasetColorMap.get(item.dataset_id) ||
                noColor;
        } else if (groupByDataset) {
            // Fallback to simple dataset coloring (datasetColorMap == the
            // legend's dataset-header palette).
            color = datasetColorMap.get(item.dataset_id) || noColor;
        } else if (colorByField === 'group') {
            color = colorMap.get(item.group) || noColor;
        } else {
            // HDBSCAN noise: cluster_topic is null and hdbscan_cluster is -1.
            // Resolve via the explicit "noise" key (gray) in cluster_topic mode;
            // cluster mode resolves naturally via String(-1) === "-1".
            const isNoise =
                item.hdbscan_cluster === -1 ||
                item.cluster === -1;
            if (useClusterTopic) {
                color = colorMap.get(item.cluster_topic)
                    || (isNoise ? colorMap.get(NOISE_LABEL) : undefined)
                    || noColor;
            } else if (useClustering) {
                color = colorMap.get(String(item.cluster)) || noColor;
            } else {
                color = colorMap.get(item.group)
                    || (isNoise ? colorMap.get(NOISE_LABEL) : undefined)
                    || noColor;
            }
        }
        // Compute sizeScale if size-by metadata is active
        let sizeScale: number | undefined;
        if (sizeByValueMap) {
            const sizeVal = sizeByValueMap.get(item.object_id);
            if (sizeVal !== undefined) {
                if (sizeByRange) {
                    // Continuous: normalize to [0.3, 1.0] range (min size 30% of max)
                    const range = sizeByRange.max - sizeByRange.min || 1;
                    sizeScale = 0.3 + 0.7 * ((Number(sizeVal) - sizeByRange.min) / range);
                } else if (sizeByDiscreteValues) {
                    // Discrete: evenly space sizes across categories
                    const idx = sizeByDiscreteValues.indexOf(String(sizeVal));
                    const count = sizeByDiscreteValues.length;
                    sizeScale = count > 1 ? 0.3 + 0.7 * (idx / (count - 1)) : 1.0;
                }
            } else {
                sizeScale = 0.3; // Default minimum for items without a value
            }
        }

        // The `date` slot on FormattedData is the value the timeline
        // slider filters against. In id-mode (no date column on the
        // dataset) we substitute the source object_id so the slider
        // maps to original CSV row order.
        // With a custom field the mapped value wins; unmapped items fall
        // back to maxDate exactly like undated points.
        const timelineValue = timelineValueMap
            ? (timelineValueMap.get(item.object_id) ?? maxDate)
            : timelineMode === 'id'
              ? Number(item.object_id)
              : item.date
                ? Date.parse(item.date)
                : maxDate;
        formattedData.push({
            x: transformX(+item.x),
            y: transformY(+item.y),
            id: item.object_id,
            color,
            title: item.title,
            date: timelineValue,
            rawDate: item.date ? Date.parse(item.date) : NaN,
            group: item.group,
            dataset_id: item.dataset_id,
            cluster_topic: item.cluster_topic,
            cluster: item.cluster,
            sizeScale,
        });
    });
    generatedProjects.forEach((item, index) => {
        formattedData.push({
            x: transformX(+item.x),
            y: transformY(+item.y),
            id: index,
            color: Uint8Array.from(theme === 'dark' ? [255, 255, 255] : [0, 0, 0]),
            title: item.title,
            date: maxDate,
            group: 'Generated Idea',
            dataset_id: -1,
        });
    });
    return formattedData;
};

// The semantic-axes time view positions points by Object.date (the
// server's /manipulate time axis), so its year labels and trendline
// buckets must read the real date — not `date`, which is the timeline
// slider value and carries a custom field's mapped value (ADR-075) when
// one is selected. Points without a rawDate (legacy callers, generated
// ideas) fall back to the slider value, which is Object.date there.
export const getTimeAxisTimestamp = (
    point: Pick<FormattedData, 'date' | 'rawDate'>
): number => point.rawDate ?? point.date;

export const createDataMap = (data: Data[]) => {
    const dataMap = new Map<number, Data>();
    data.forEach((item) => {
        dataMap.set(item.id, item);
    });
    return dataMap;
};

export const onDataClick = async (
    item: Data,
    viewState: ViewState,
    setViewState: (viewState: ViewState) => void,
    zoomLevel: number,
    setSidebarObject: (item: FullData) => void,
    cursorSelected: boolean,
    addSelected: boolean,
    addObjectToList: (object: FullData) => void,
    removeObjectFromList: (object: FullData) => void,
    color?: any[],
    flyToTarget?: [number, number]
) => {
    if (cursorSelected) {
        // When snap-to-grid is active the visible point is at the snapped
        // position, not item.x/item.y (the original UMAP coords). Flying
        // to item.x/item.y would jump the camera to wherever the point
        // was BEFORE snapping, which can be off-screen. Callers pass the
        // snapped position via flyToTarget when relevant; otherwise we
        // fall back to the raw item coords (no snap-to-grid case).
        const [tx, ty] = flyToTarget ?? [item.x, item.y];
        const newTarget: [number, number, number] = [tx, ty, 0];

        // Only zoom in if currently zoomed out past the target level;
        // if already zoomed in further, keep the current zoom
        const newZoom = viewState.zoom > zoomLevel ? viewState.zoom : zoomLevel;

        // Spread the existing viewState so constraints like maxZoom are
        // preserved across the fly-to; dropping them lets the user zoom
        // past the configured ceiling and breaks the layer hand-offs.
        setViewState({
            ...viewState,
            target: newTarget,
            zoom: newZoom,
            transitionDuration: 1000,
            transitionInterpolator: new LinearInterpolator({
                transitionProps: ['target', 'zoom'],
            }),
            transitionEasing: (t: number) => -(Math.cos(Math.PI * t) - 1) / 2,
        });

        // Select the clicked point synchronously from the data we already have.
        // The selection bbox + Selection panel are driven by sidebarObject, so
        // deferring this until after the /object fetch left the highlight on the
        // previously selected point while the camera flew to the new one —
        // re-selecting (point already selected, or clicking a Q&A citation)
        // looked broken. The fetch below enriches the panel with full
        // text/link/image. id mirrors the rendered point's id (object_id), the
        // same value /object returns, so the highlight match stays consistent.
        setSidebarObject({
            id: item.id,
            title: item.title ?? '',
            text: '',
            link: '',
            image: '',
            group: item.group ?? '',
            datasetId: item.dataset_id,
        } as FullData);
    }

    const url = BASE_URL + `/object/${item.id}`;

    try {
        const response = await fetch(url, { credentials: 'include' });
        if (!response.ok) {
            console.error('[onDataClick] HTTP error:', response.status, response.statusText);
            return;
        }
        const data = await response.json();
        if (cursorSelected) {
            setSidebarObject(data);
        } else if (addSelected) {
            addObjectToList(data);
        } else if (!addSelected) {
            removeObjectFromList(data);
        }
    } catch (error) {
        console.error('[onDataClick] Failed to fetch object data:', error);
    }
};

/**
 * Build a legend map from sub-cluster labels at a given hierarchy level.
 * Maps label text → color for display in the legend.
 */
// Resolve a sub-cluster assignment key to its user-facing legend label.
// A key is either "L{level}_{id}" or the outlier sentinel. Points that don't
// subdivide at the active level carry an *ancestor's* key (see
// computeSubClusterAssignments), so we resolve against the key's own level —
// not the active level — which is why every color on the map maps to a label.
export const subKeyToLabel = (
    subKey: string,
    clusterLabels: ClusterLabel[]
): string => {
    if (subKey === OUTLIER_KEY) return NOISE_LABEL;
    const m = /^L(\d+)_(\d+)$/.exec(subKey);
    if (!m) return subKey;
    const keyLevel = Number(m[1]);
    const id = Number(m[2]);
    const label = clusterLabels.find(
        (l) => l.hierarchy_level === keyLevel && l.id === id
    );
    return label ? label.label : subKey;
};

export const createSubClusterLegendMap = (
    level: number,
    clusterLabels: ClusterLabel[],
    subClusterColorMap: Map<string, Uint8Array>,
    levelAssignments?: Map<number, string>
): Map<string, Uint8Array> => {
    const legendMap = new Map<string, Uint8Array>();

    // Preferred path: build from the keys actually assigned at this level. This
    // set includes carried-over parent keys (clusters not subdivided at this
    // level keep an ancestor's color) and outliers, so the legend lists every
    // color rendered on the map — not just labels whose hierarchy_level matches.
    if (levelAssignments && levelAssignments.size > 0) {
        const seen = new Set<string>();
        for (const subKey of Array.from(levelAssignments.values())) {
            if (seen.has(subKey)) continue;
            seen.add(subKey);
            const color = subClusterColorMap.get(subKey);
            if (!color) continue;
            const label = subKeyToLabel(subKey, clusterLabels);
            if (!legendMap.has(label)) legendMap.set(label, color);
        }
        return legendMap;
    }

    // Fallback (no assignments available): list only this level's own labels.
    for (const label of clusterLabels) {
        if (label.hierarchy_level !== level) continue;
        const key = `L${level}_${label.id}`;
        const color = subClusterColorMap.get(key);
        if (color) {
            legendMap.set(label.label, color);
        }
    }
    return legendMap;
};

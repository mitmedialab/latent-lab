import React, { useMemo, useState, useRef, useEffect, useCallback } from 'react';
import { useDebounce } from 'react-use';
import DeckGL, { DeckGLRef } from '@deck.gl/react';
import { line as d3Line, curveBasis } from 'd3-shape';
import {
    ScatterplotLayer,
    TextLayer,
    GeoJsonLayer,
    ScatterplotLayerProps,
    PathLayer,
    LineLayer,
    IconLayer,
    PolygonLayer,
    BitmapLayer,
} from '@deck.gl/layers';
import RoundedIconLayer from './layers/RoundedIconLayer';
import PointsLayer from './layers/PointsLayer';
import { polygonHull } from 'd3';
import { Feature, Geometry, GeoJsonProperties } from 'geojson';
import { OrthographicView, LinearInterpolator } from '@deck.gl/core';
import { ViewStateChangeParameters } from '@deck.gl/core/src/controllers/controller';
import {
    CollisionFilterExtension,
    DataFilterExtension,
    PathStyleExtension,
} from '@deck.gl/extensions';
import useWindowSize from './hooks/useWindowSize';
import FormattedData from './types/FormattedData';
import FormattedTopic from './types/FormattedTopic';
import ViewState from './types/ViewState';
import { useContourData } from './hooks/useContourData';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { createFormattedData, getLapJVCenter, getTimeAxisTimestamp, onDataClick, mapClusterFields, NOISE_LABEL, subKeyToLabel, resolveDiscreteCategory } from './utils/data';
import { isOutsideLegendSearch } from '@/components/Legend/legendSearch';
import { createdFormattedTopics, createFormattedHierarchyLabels, computeSubClusterAssignments, buildSubClusterColorMap, computeLineageLabelIds } from './utils/topics';
import { createScaleFunctions } from './utils/transform';
import { appendedRange, useIncrementalArrayMemo, useIncrementalFold } from './utils/incremental';
import { computeSnapToGridPositions, snapTopicPositions, snapHierarchyLabelPositions } from './utils/snapToGrid';
import {
    buildFillColors,
    buildFilterValues,
    buildLineColors,
    buildLineWidths,
    buildPositions,
    buildRadii,
    createPointCloudData,
    PointColorInputs,
} from './utils/pointBuffers';
import {
    EMPTY_POINTS,
    orthographicViewBounds,
    selectPointsInBounds,
} from './utils/viewportCull';
import {
    countInBounds,
    densityGateMinZoom,
    progressiveThumbnailsShowing,
} from './utils/thumbnailGate';
import { planAtlasLayers } from './utils/thumbnailLayers';
import { MAIL_CARD_SCREEN_WIDTH, isMailCardDataset } from './utils/mailCards';
import { useMailCards } from './hooks/useMailCards';
import { stackModelMatrix, stackZ, stackZStep, useStackRanks } from './utils/stackOrder';
import { useAtlas } from './hooks/useAtlas';

import { BASE_URL } from '@/constants';
import { arrayExtent } from '@/utils';
import Data from '@/types/Data';
import DataBounds from '@/types/DataBounds';
import FullData from '@/types/FullData';
import SearchResult from '@/types/SearchResult';
import Topic from '@/types/Topic';
import { DisplayModeOptions } from '../Settings/types/DisplayMode';
import { BucketsLayerProperties } from './types/BucketLayerProperties';
import {
    BucketLabelSides,
    calculateBoundingBox,
    createBucketData,
    isInBoundingBox,
} from './utils/buckets';
import { BucketsData } from './types/BucketsData';
import { useLapJVOnTopics } from './hooks/useLapJV';
import { useToolSelectionStore } from '@/stores/useToolSelectionStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { emitTelemetryEvent } from '@/stores/useKioskTelemetryStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { TimelineMode } from '@/utils/timeline';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useSemanticAxesStore } from '@/stores/useSemanticAxesStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import { useTopicManagementStore } from '@/stores/useTopicManagementStore';
import { useMetadataFiltersStore } from '@/stores/useMetadataFiltersStore';
import { useThemeStore } from '@/stores/useThemeStore';
import { useClusterLabels } from '@/hooks/useClusterLabels';
import { useConvergence } from '@/hooks/useConvergence';
import { useFontReady } from '@/hooks/useFontReady';
import { useMirrorMapStore } from '@/stores/useMirrorMapStore';
import { clusterKeyOf, summarize } from '@/lib/brand/mirror/clusters';
import MirrorMapLabels from '@/components/brand/mirror/MapLabels';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useThrottledValue } from '@/hooks/useThrottledValue';
import { useLatentManipulationStore } from '@/stores/useLatentManipulationStore';
import Lasso from '@/components/Lasso';
import BoundingBox from '@/components/BoundingBox';
import SelectionConnector from './SelectionConnector';
import styles from './Visualization.module.css';
import Dataset from '@/types/Dataset';
import Polygondata from './types/PolygonData';

import { GeometryMode } from '../SistersViewSelector/utils';
import {
    THREAD_FOCUS_WIDTH,
    THREAD_LINE_ALPHA,
    THREAD_LINE_WIDTH,
    ThreadSegment,
    buildThreadSegments,
    focusAlpha,
    isThreadDataset,
} from './utils/threadLines';
import { filescapeTitleFill, filescapeTitleRim, filescapeTitleText } from './utils/filescapeTitles';
// import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';


// sets up camera for 2D visualisation (init view state)
const view = new OrthographicView({
    id: 'visualization',
    controller: true,
    near: -1000,
    far: 1000,
});
const initialViewState = {
    rotationX: 0,
    rotationOrbit: 0,
    zoom: 0,
    minZoom: -1,
    maxZoom: 40,
};

const padding = 256;

// Algorithmic Mirror (ADR-074, mirror-design/mirror-map.html): the map
// draws small platform-coloured squares, dotted density contours and the
// cluster names as DOM pills (MirrorMapLabels). Every branch below that
// reads this is a no-op on platform and filescape.
const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';
const IS_FILESCAPE = ACTIVE_BRAND.slug === 'filescape';
// Resting conversation lines: ink on a light map, white on a dark one.
const THREAD_INK_LIGHT: [number, number, number, number] = [28, 48, 78, THREAD_LINE_ALPHA];
const THREAD_INK_DARK: [number, number, number, number] = [255, 255, 255, THREAD_LINE_ALPHA];
const EMPTY_THREAD_LINES = {
    segments: [] as ThreadSegment<FormattedData>[],
    byThread: new Map<number, ThreadSegment<FormattedData>[]>(),
};
type TitleAccessor = (data: FormattedData) => number[];
/** The title layer's colour accessors: the platform's as given, filescape's
 *  derived from them point by point (white pill, ink text, cluster rim). */
function titlePillColors(platform: { text: TitleAccessor; fill: TitleAccessor; border: TitleAccessor }) {
    if (!IS_FILESCAPE) {
        return { getColor: platform.text, getBackgroundColor: platform.fill, getBorderColor: platform.border };
    }
    return {
        getColor: (d: FormattedData) => filescapeTitleText(platform.text(d)),
        getBackgroundColor: (d: FormattedData) => filescapeTitleFill(platform.fill(d)),
        getBorderColor: (d: FormattedData) => filescapeTitleRim(platform.fill(d)),
    };
}

// The mock's dot half-size at the fitted view (W < 500: 1.3) and its
// alpha; dots grow as zoom^0.4 on screen (R / zoom^0.6 in world space).
const MIRROR_DOT_RADIUS = 1.7;
const MIRROR_DOT_RADIUS_SMALL = 1.3;
const MIRROR_DIM_ALPHA = 30;
// One zoom-button press, as in the mock (×1.6).
const MIRROR_ZOOM_STEP = Math.log2(1.6);
// Picking a cluster zooms to at least the mock's 2.6× (phones 2.2×).
const MIRROR_FOCUS_ZOOM = Math.log2(2.6);
const MIRROR_FOCUS_ZOOM_SMALL = Math.log2(2.2);

// Stable empty input for the scale memo while server bounds drive the scale.
const EMPTY_DATA: Data[] = [];

// deck.gl `_dataDiff` for the dot layer: during a progressive load each
// commit hands the layer the previous formatted array plus appended rows, so
// only those rows' attributes are regenerated and uploaded (see
// utils/incremental.ts). Anything else is a full update, as before.
const dotLayerDataDiff = (newData: unknown, oldData?: unknown) =>
    appendedRange(newData as unknown[] | undefined, oldData as unknown[] | undefined);
const zoomToLevel = 4; // zoom level at which to zoom to a data point

// Viewport culling margin for the per-point title / thumbnail layers, as a
// fraction of the viewport on every side (0.5 = a window twice the viewport
// in each axis), so nothing pops in while panning. See utils/viewportCull.ts.
const DETAIL_CULL_MARGIN = 0.5;

// Width of the dot outline drawn around the sidebar's selected item.
const SELECTED_DOT_LINE_WIDTH = 6;

// Reference-stable collision-test props. deck.gl compares object props by
// identity, so an inline `{ sizeScale: n }` made every rebuild of these
// label layers a prop change.
const PREVIEW_COLLISION_TEST_PROPS = { sizeScale: 1.5 };
const LABEL_COLLISION_TEST_PROPS = { sizeScale: 3 };

// Layers that render whole sister GROUPS (View Sisters display mode).
// Hovering any of them sticky-expands that group's individual chunks.
const SISTER_GEOMETRY_LAYER_IDS = new Set([
    'sister-centroid-layer',
    'sister-lines-all-layer',
    'sister-polygon-layer',
    'sister-two-point-line-layer',
    'sister-single-points-layer',
    'sister-aligned-lines-layer',
]);

// Inline 1×1 solid white PNG used as the iconAtlas for the
// missing-thumbnail placeholder layer. RoundedIconLayer tints this
// across the icon (so vColor becomes the fill) and draws vBorderColor
// as a rounded outline around it — net effect is a translucent grey
// box wherever a data point has no real thumbnail in the atlas (e.g.
// the PDF chunk's sibling-alias didn't apply, or the parser failed to
// render this file). Without this, those items just vanished from the
// progressive-disclosure zoom (their title appeared in "above the
// thumbnail" position with empty space below) — see screenshot 2 in
// the test-us2 bug report.
const PLACEHOLDER_ATLAS_URL =
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==';
const PLACEHOLDER_ICON_MAPPING = {
    placeholder: { x: 0, y: 0, width: 1, height: 1, anchorX: 0.5, anchorY: 0.5 },
};

// buildSisterData's result while the sisters view is not displayed.
const EMPTY_SISTER_DATA = {
    polygonDataArray: [] as Polygondata[],
    singleLinesArray: [] as Polygondata[],
    singlePointsArray: [] as Polygondata[],
};

interface tempDataset {
    id: number;
    slug: string;
}

interface IconMetadata {
    x: number; // Normalized x-coordinate
    y: number; // Normalized y-coordinate
    width: number; // Normalized width
    height: number; // Normalized height
    original_width: number; // Original pixel width (optional for debugging)
    original_height: number; // Original pixel height (optional for debugging)
}

interface VisualizationProps {
    className: string;
    dataset: Dataset;
    data: Data[];
    topics: Topic[];
    visualizationLoaded: boolean;
    sidebarObject: FullData | undefined;
    maxDate: number;
    timelineMode?: TimelineMode;
    // ADR-075: object_id → slider value for a custom timeline field.
    timelineValueMap?: Map<number, number> | null;
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    hybridColorMap?: Map<string, Uint8Array>;
    setVisualizationLoaded: (visualizationLoaded: boolean) => void;
    setSidebarObject: (item: FullData) => void;
    groupByDataset: boolean;
    keepSearch: boolean;
    targetDatasetId: number;
    colorSchemes: Record<string, (t: number) => string>;
    metadataValueMap?: Map<number, string | number>;
    metadataColorMap?: Map<string, Uint8Array>;
    sizeByData?: import('@/hooks/useColorMaps').SizeByData;
    atlasVersion?: number;
    initialBounds?: DataBounds | null;
    isStreaming?: boolean;
    // Per-object DTW trajectory-alignment values (traj_step /
    // traj_deviation metadata columns) for the sisters "Aligned" geometry.
    trajAlignment?: {
        stepByObjectId: Map<number, number>;
        deviationByObjectId: Map<number, number>;
    };
}



interface SisterCentroid {
    id: string;
    x: number;
    y: number;
    color: Uint8Array;
    title: string;
    group: string | number;
    dataset_id: number;
    date: string;
    cluster?: number; // Majority vote of cluster for this sister group
}



function buildSisterData(
    data: Data[],
    transformX: (x: number) => number,
    transformY: (y: number) => number,
    colorMap: Map<string, Uint8Array>,
    datasetColorMap: Map<number, Uint8Array>,
    useClustering: boolean = false,
    resolvedColorByObjectId?: Map<number, Uint8Array>
): {
    polygonDataArray: Polygondata[];
    singleLinesArray: Polygondata[];
    singlePointsArray: Polygondata[];
} {
    const dataMap: Map<number | string, Polygondata> = new Map();
    // Per-group member colors, in insertion order — the group's final color
    // is the majority vote over these (a group can span legend categories).
    const pointColorsByGroup: Map<number | string, Uint8Array[]> = new Map();
    const defaultColor = Uint8Array.from([255, 200, 200]);

    for (const item of data) {
        // If sisters is null/undefined, treat each item as its own group using object_id
        // This ensures items without sisters are displayed as individual points
        const sisterId = item.sisters != null ? item.sisters : `single_${item.object_id || item.id}`;

        // Per-item color under the ACTIVE color-by mode when available
        // (metadata column, cluster topic, cluster, group, hybrid — the same
        // color the point renders with on the topological map). Fallbacks
        // keep the legacy behavior when the resolved map is absent:
        //   kmeans clustering → cluster color; otherwise dataset → group → default
        let color: Uint8Array;
        const resolved = resolvedColorByObjectId?.get(item.object_id ?? item.id);
        if (resolved) {
            color = resolved;
        } else if (useClustering && item.cluster != null) {
            color = colorMap.get(String(item.cluster)) || defaultColor;
        } else {
            color =
                datasetColorMap.get(item.dataset_id) ||
                colorMap.get(item.group) ||
                defaultColor;
        }

        const groupColors = pointColorsByGroup.get(sisterId);
        if (groupColors) groupColors.push(color);
        else pointColorsByGroup.set(sisterId, [color]);

        const point: [number, number] = [
            transformX(item.x),
            transformY(item.y),
        ];

        const existing = dataMap.get(sisterId);

        if (!existing) {
            // First time we see this sisterId → create entry
            dataMap.set(sisterId, {
                id: String(sisterId),          // id represents the sister group
                path: [point],                 // start path with first point
                color,
                dataset_id: item.dataset_id,
                group: item.group,
                date: item.date,
                title: item.title,
                clusters: item.cluster != null ? [item.cluster] : undefined,
            });
        } else {
            // Same sisterId → push another point into its path
            existing.path.push(point);
            // Store cluster for this point
            if (item.cluster != null) {
                if (!existing.clusters) {
                    existing.clusters = [];
                }
                existing.clusters.push(item.cluster);
            }
        }
    }

    // Compute majority vote for cluster for each sister group
    dataMap.forEach((value, key) => {
        if (value.clusters && value.clusters.length > 0) {
            // Compute majority vote (most common value)
            const counts = new Map<number, number>();
            for (const cluster of value.clusters) {
                counts.set(cluster, (counts.get(cluster) || 0) + 1);
            }
            let maxCount = 0;
            let majorityCluster: number | undefined;
            Array.from(counts.entries()).forEach(([cluster, count]) => {
                if (count > maxCount) {
                    maxCount = count;
                    majorityCluster = cluster;
                }
            });
            value.cluster = majorityCluster;
        }

        // Group color = majority vote over the members' per-item colors, so
        // the geometry matches what the legend shows for most of its chunks
        // (covers kmeans/hdbscan clusters, metadata columns, groups alike).
        const memberColors = pointColorsByGroup.get(key);
        if (memberColors && memberColors.length > 1) {
            const colorCounts = new Map<string, { c: Uint8Array; n: number }>();
            for (const c of memberColors) {
                const k = `${c[0]},${c[1]},${c[2]}`;
                const e = colorCounts.get(k);
                if (e) e.n += 1;
                else colorCounts.set(k, { c, n: 1 });
            }
            let bestN = 0;
            colorCounts.forEach(({ c, n }) => {
                if (n > bestN) {
                    value.color = c;
                    bestN = n;
                }
            });
        }
    });

    // Now split into polygons / lines / single points
    const polygonDataArray: Polygondata[] = [];
    const singleLinesArray: Polygondata[] = [];
    const singlePointsArray: Polygondata[] = [];

    dataMap.forEach((value) => {
        const len = value.path.length;

        if (len >= 3) {
            polygonDataArray.push(value);
        } else if (len === 2) {
            singleLinesArray.push(value);
        } else {
            singlePointsArray.push(value);
        }
    });


    return { polygonDataArray, singleLinesArray, singlePointsArray };
}




const Visualization = ({
    className,
    dataset,
    data,
    topics,
    visualizationLoaded,
    sidebarObject,
    maxDate,
    timelineMode = 'date',
    timelineValueMap = null,
    colorMap,
    datasetColorMap,
    hybridColorMap,
    setVisualizationLoaded,
    setSidebarObject,
    groupByDataset,
    keepSearch,
    targetDatasetId,
    colorSchemes,
    metadataValueMap,
    metadataColorMap,
    sizeByData,
    atlasVersion,
    initialBounds = null,
    isStreaming = false,
    trajAlignment,
}: VisualizationProps) => {
    const visualizationRef = useRef<DeckGLRef>(null);
    const { isMobileLandscape } = useIsMobile();

    // Theme store
    const theme = useThemeStore((s) => s.theme);

    // Store subscriptions use selectors: a whole-store subscription re-rendered
    // this component (and its ~15 layer memos) on every write to any field of
    // the store — including hoveredLegendKey, which it writes itself on every
    // hover, so each hover event cost two renders instead of one.
    // Topic Management store
    const numTopics = useTopicManagementStore((s) => s.numTopics);
    // console.log(data);

    // Tool Selection store
    const cursorSelected = useToolSelectionStore((s) => s.cursorSelected);
    const addSelected = useToolSelectionStore((s) => s.addSelected);
    const lassoSelected = useToolSelectionStore((s) => s.lassoSelected);
    const boxSelectSelected = useToolSelectionStore((s) => s.boxSelectSelected);

    // Visualization Config store
    const displayMode = useVisualizationConfigStore((s) => s.displayMode);
    const selectedPalette = useVisualizationConfigStore((s) => s.selectedPalette);
    const forceThumbnailsSetting = useVisualizationConfigStore(
        (s) => s.forceThumbnailsVisible
    );
    // A filescape Mail landscape has no tiles to force: it draws a card for
    // each message in view instead (utils/mailCards.ts), so Show Thumbnails
    // is off here whatever the store says (the Settings panel hides it).
    const mailCards = isMailCardDataset(dataset);
    const forceThumbnailsVisible = forceThumbnailsSetting && !mailCards;
    const showThreads = useVisualizationConfigStore((s) => s.showThreads);
    const useClusterTopic = useVisualizationConfigStore((s) => s.useClusterTopic);
    const useClustering = useVisualizationConfigStore((s) => s.useClustering);
    const enableTopicSelection = useVisualizationConfigStore(
        (s) => s.enableTopicSelection
    );
    const labellingMethod = useVisualizationConfigStore((s) => s.labellingMethod);
    const contourRenderMode = useVisualizationConfigStore((s) => s.contourRenderMode);
    const contourRenderInterval = useVisualizationConfigStore(
        (s) => s.contourRenderInterval
    );
    const colorByField = useVisualizationConfigStore((s) => s.colorByField);
    const colorByFieldType = useVisualizationConfigStore((s) => s.colorByFieldType);
    const legendZOrder = useVisualizationConfigStore((s) => s.legendZOrder);
    const snapToGrid = useVisualizationConfigStore((s) => s.snapToGrid);
    const thumbnailFill = useVisualizationConfigStore((s) => s.thumbnailFill);
    const setActiveHierarchyLevel = useVisualizationConfigStore(
        (s) => s.setActiveHierarchyLevel
    );
    const setSubClusterColorMap = useVisualizationConfigStore(
        (s) => s.setSubClusterColorMap
    );
    const setSubClusterAssignments = useVisualizationConfigStore(
        (s) => s.setSubClusterAssignments
    );

    // Search QA store
    const searchResult = useSearchQAStore((s) => s.searchResult);
    const qaSearchResults = useSearchQAStore((s) => s.qaSearchResults);
    const setSearchResult = useSearchQAStore((s) => s.setSearchResult);
    const keywordMatchIds = useSearchQAStore((s) => s.keywordMatchIds);
    const focusObjectId = useSearchQAStore((s) => s.focusObjectId);
    const setFocusObjectId = useSearchQAStore((s) => s.setFocusObjectId);
    const keywordMatchSet = useMemo(
        () => (keywordMatchIds ? new Set(keywordMatchIds) : null),
        [keywordMatchIds]
    );

    // Metadata Filters store
    const metadataFilteredIds = useMetadataFiltersStore((s) => s.filteredObjectIds);

    // Timeline store
    const timelineRange = useTimelineStore((s) => s.timelineRange);
    const timeWindow = useTimelineStore((s) => s.timeWindow);

    // For scatter layer GPU filtering - updates immediately
    // No deferral needed since DataFilterExtension handles this on GPU
    const scatterFilterRange = timelineRange;

    // For expensive JS operations (buckets, contours) - configurable throttle or debounce
    const [delayedTimelineRange, setDelayedTimelineRange] = useState(timelineRange);
    const lastUpdateRef = useRef<number>(0);

    // Throttle mode: updates at regular intervals while dragging
    useEffect(() => {
        if (contourRenderMode !== 'throttle') return;

        const now = Date.now();
        if (now - lastUpdateRef.current >= contourRenderInterval) {
            setDelayedTimelineRange(timelineRange);
            lastUpdateRef.current = now;
        } else {
            // Schedule an update for when the throttle period ends
            const timeout = setTimeout(() => {
                setDelayedTimelineRange(timelineRange);
                lastUpdateRef.current = Date.now();
            }, contourRenderInterval - (now - lastUpdateRef.current));
            return () => clearTimeout(timeout);
        }
    }, [timelineRange, contourRenderMode, contourRenderInterval]);

    // Debounce mode: waits until dragging stops before updating
    useDebounce(
        () => {
            if (contourRenderMode === 'debounce') {
                setDelayedTimelineRange(timelineRange);
            }
        },
        contourRenderInterval,
        [timelineRange, contourRenderMode, contourRenderInterval]
    );

    // Alias for backwards compatibility
    const throttledTimelineRange = delayedTimelineRange;

    // Visualization Selection store (for advanced methods)
    const selectedGroups = useVisualizationSelectionStore((s) => s.selectedGroups);
    const setAllGroupNames = useVisualizationSelectionStore((s) => s.setAllGroupNames);
    const selectedObjectIds = useVisualizationSelectionStore(
        (s) => s.selectedObjectIds
    );
    const setSelectedObjectIds = useVisualizationSelectionStore(
        (s) => s.setSelectedObjectIds
    );
    const objectsInList = useVisualizationSelectionStore((s) => s.objectsInList);
    const toggleSelectedObjectId = useVisualizationSelectionStore(
        (s) => s.toggleSelectedObjectId
    );
    const addObjectToList = useVisualizationSelectionStore((s) => s.addObjectToList);
    const removeObjectFromList = useVisualizationSelectionStore(
        (s) => s.removeObjectFromList
    );
    const addObjectsToList = useVisualizationSelectionStore((s) => s.addObjectsToList);
    const removeObjectsFromList = useVisualizationSelectionStore(
        (s) => s.removeObjectsFromList
    );
    const setObjectsInList = useVisualizationSelectionStore((s) => s.setObjectsInList);
    const setHoveredLegendKey = useVisualizationSelectionStore(
        (s) => s.setHoveredLegendKey
    );
    const legendSearchKeys = useVisualizationSelectionStore(
        (s) => s.legendSearchKeys
    );
    const geometryMode = useVisualizationSelectionStore((s) => s.geometryMode);

    // Stable primitive signature of the active highlight set (Q&A results,
    // keyword matches, manual list). Used as a deck.gl updateTrigger for the
    // previews-layer: it's a composite TextLayer, and passing the raw
    // qaSearchResults object / Set references through TextLayer's sub-layer
    // updateTrigger forwarding can miss the change, leaving off-search title
    // backgrounds fully colored instead of grayed. A primitive that only
    // changes when the set changes recolors them reliably.
    const highlightSignature = useMemo(() => {
        const qa = qaSearchResults?.top_object_ids?.length
            ? qaSearchResults.top_object_ids.join(',')
            : '';
        const kw = keywordMatchSet ? Array.from(keywordMatchSet).join(',') : '';
        const list = objectsInList.size
            ? Array.from(objectsInList)
                  .map((item: any) => item.id)
                  .join(',')
            : '';
        return `${qa}|${kw}|${list}`;
    }, [qaSearchResults, keywordMatchSet, objectsInList]);

    // Id-index of the manual selection list. The color accessors run once per
    // point (800k at scale), so membership checks must be O(1) — the previous
    // Array.from(objectsInList).some(...) inside each accessor made every
    // selection cost O(points × selectionSize) per layer.
    const objectsInListIds = useMemo(() => {
        const ids = new Set<number>();
        objectsInList.forEach((item: FullData) => ids.add(item.id));
        return ids;
    }, [objectsInList]);

    // Semantic Axes store
    const { semanticAxesActive, xAxis, yAxis, isSemanticAxesSubmitting } =
        useSemanticAxesStore();

    // Visualization Data store
    const dataInView = useVisualizationDataStore((s) => s.dataInView);
    const setDataInView = useVisualizationDataStore((s) => s.setDataInView);
    const generatedProjects = useVisualizationDataStore((s) => s.generatedProjects);
    // Latest dataInView for the list-mutation callbacks below, so their
    // identity (a dependency of the big layer memos) doesn't change on every
    // debounced viewport update.
    const dataInViewRef = useRef(dataInView);
    useEffect(() => {
        dataInViewRef.current = dataInView;
    }, [dataInView]);

    // Convergence Lens: fetch the field for the displayed pair (the hook is
    // enabled only while the lens is on AND exactly one overlay is shown).
    const displayedDatasetIds = useVisualizationDataStore(
        (s) => s.displayedDatasetIds
    );
    const convergenceVisible = useVisualizationConfigStore(
        (s) => s.convergenceVisible
    );
    const convergenceOpacity = useVisualizationConfigStore(
        (s) => s.convergenceOpacity
    );
    const additionalDatasetIds = useMemo(
        () => displayedDatasetIds.filter((id) => id !== targetDatasetId),
        [displayedDatasetIds, targetDatasetId]
    );
    const { convergence } = useConvergence(
        targetDatasetId,
        additionalDatasetIds
    );

    // Loading State store

    // Lasso completion handler
    const handleLassoComplete = (selectedData: FullData[]) => {
        if (addSelected) {
            addObjectsToList(selectedData);
        } else {
            if (objectsInList.size === 0) {
                // "Show all" minus selected = populate with all visible except selected
                const idsToRemove = new Set(selectedData.map((d) => d.id));
                const remaining = dataInView.filter((d) => !idsToRemove.has(d.id));
                setObjectsInList(new Set(remaining as unknown as FullData[]));
            } else {
                removeObjectsFromList(selectedData);
            }
        }
    };

    // Wrap removeObjectFromList for single-point minus on empty list
    const handleRemoveFromList = useCallback((object: FullData) => {
        if (objectsInList.size === 0) {
            const remaining = dataInViewRef.current.filter((d) => d.id !== object.id);
            setObjectsInList(new Set(remaining as unknown as FullData[]));
        } else {
            removeObjectFromList(object);
        }
    }, [objectsInList.size, setObjectsInList, removeObjectFromList]);

    // Poll until the deck instance becomes fully valid.
    useEffect(() => {
        const interval = setInterval(() => {
            const deckInstance = visualizationRef.current?.deck;
            // Check for a non-zero width and a valid WebGL device.
            if (deckInstance && deckInstance.width && deckInstance.height) {
                setVisualizationLoaded(true);
                // console.log('viz Deck loaded:', deckInstance);
                clearInterval(interval);
            }
        }, 50); // check every 50ms
        return () => clearInterval(interval);
    }, [visualizationRef, setVisualizationLoaded]);

    // During progressive loading, size dots and zoom thresholds against the
    // FINAL point count (known up-front from bounds.total) instead of the
    // currently-loaded count. Otherwise every arriving chunk would resize the
    // dots and shift the title/thumbnail thresholds mid-animation — the same
    // data.length change that drives the zoom-out would also rescale the dots,
    // so nothing settled. Falls back to the live count when there are no
    // streaming bounds (non-progressive render).
    const effectivePointCount = initialBounds?.total ?? data.length;

    // Compute zoom thresholds as stable memoized values (not module-level mutations)
    const previewCutOff = useMemo(() => {
        if (effectivePointCount >= 100000) return 16;
        if (effectivePointCount >= 10000) return 8;
        if (effectivePointCount >= 1000) return 4;
        return 3;
    }, [effectivePointCount]);

    // Thumbnails appear at a higher zoom level than titles (progressive disclosure)
    const thumbnailCutOff = useMemo(() => {
        return previewCutOff + 2;
    }, [previewCutOff]);

    const searchZoomToLevel = useMemo(() => {
        if (effectivePointCount < 1000) return 1;
        return 3;
    }, [effectivePointCount]);

    const windowSize = useWindowSize();
    const [viewState, setViewState] = useState<ViewState>(initialViewState);
    // deck.gl inverts the view matrix on every pan/zoom and in our viewport
    // filter; a NaN/Infinity zoom or target (e.g. bounds from an empty or
    // unloaded dataset) makes that matrix singular and unproject() returns
    // null, which crashed the map. Deck only ever sees a finite view.
    const safeViewState = useMemo<ViewState>(() => {
        const vs = viewState as ViewState & { target?: number[]; zoom?: number };
        const finite = (n: unknown) => typeof n === 'number' && Number.isFinite(n);
        const zoomOk = finite(vs.zoom);
        const targetOk = Array.isArray(vs.target) && vs.target.slice(0, 2).every(finite);
        if (zoomOk && targetOk) return viewState;
        return {
            ...viewState,
            zoom: zoomOk ? vs.zoom : initialViewState.zoom,
            target: targetOk ? vs.target : [0, 0, 0],
        } as ViewState;
    }, [viewState]);
    // Latest viewState for event handlers (onClick fly-to). Handlers read the
    // ref so the big data-layer props memo doesn't have to depend on the whole
    // viewState object — that dependency rebuilt it on every pan/zoom frame.
    const viewStateRef = useRef(viewState);
    useEffect(() => {
        viewStateRef.current = viewState;
    }, [viewState]);

    // Auto-center refs (effect is placed after formattedData/snapResult are defined)
    const autoCenterThreshold = useMemo(() => thumbnailCutOff + 3, [thumbnailCutOff]);
    const autoCenteredRef = useRef(false);
    const userHasInteractedRef = useRef(false);

    // World position the auto-center effect has locked onto. Read by
    // onViewStateChange to override the controller's cursor-tracking
    // target adjustment while the user keeps wheel-zooming past the
    // threshold — so the focused thumbnail stays at viewport center
    // until they pan to switch.
    const autoCenterTargetRef = useRef<[number, number] | null>(null);

    // Track whether the user is mid-zoom so transient "null" hover events
    // (deck.gl's picking buffer can briefly fail to pick the same instance
    // while a layer's geometry shifts under the cursor between frames)
    // don't clobber the active hover state. Without this, hovering a
    // thumbnail and then scroll-zooming makes the hover border vanish on
    // the first wheel tick. The ref is reset 200 ms after the last zoom
    // change so steady-state mouse-off does still clear hover normally.
    const isZoomingRef = useRef(false);
    const zoomingTimeoutRef = useRef<NodeJS.Timeout | null>(null);

    // map.interaction telemetry — collapse a continuous pan/zoom burst into a
    // single telemetry event emitted 2 s after activity quiets (kiosk mode only;
    // emitTelemetryEvent is a no-op otherwise). Refs track the burst start, the
    // last activity timestamp, the final zoom level, and the quiet timer.
    const mapBurstStartRef = useRef<number | null>(null);
    const mapBurstLastTsRef = useRef<number>(0);
    const mapBurstZoomRef = useRef<number>(0);
    const mapBurstTimerRef = useRef<NodeJS.Timeout | null>(null);
    useEffect(() => {
        return () => {
            if (mapBurstTimerRef.current)
                clearTimeout(mapBurstTimerRef.current);
        };
    }, []);

    const handleVisualizationLoaded = () => setVisualizationLoaded(true);

    const [isMetaKeyPressed, setIsMetaKeyPressed] = useState(false);
    const [isCtrlKeyPressed, setIsCtrlKeyPressed] = useState(false);

    useEffect(() => {
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.metaKey) {
                setIsMetaKeyPressed(true);
            }
            if (event.ctrlKey) {
                setIsCtrlKeyPressed(true);
            }
        };

        window.addEventListener('keydown', handleKeyDown);

        return () => {
            window.removeEventListener('keydown', handleKeyDown);
        };
    }, []);

    // The thumbnail atlas (hooks/useAtlas.ts): fetched once per slug /
    // atlasVersion, and re-polled while a v2 dataset is still building it.
    const {
        atlases,
        metadata: atlasMetadata,
        widths: atlasWidths,
        heights: atlasHeights,
    } = useAtlas(dataset.slug, BASE_URL, atlasVersion);
    // Legacy single-value aliases for backwards compatibility in deps
    const atlasWidth = atlasWidths[0] ?? 2048;
    const atlasHeight = atlasHeights[0] ?? 2048;

    const computeZoomLevel = (data: Data[] | FormattedData[]) => {
        const { xMin, xMax, yMin, yMax } = calculateBoundingBox(data);

        const zoom = Math.min(
            Math.log2(360 / (xMax - xMin)) - 1,
            Math.log2(180 / (yMax - yMin)) - 1
        );
        return zoom;
    };

    // scale and center datapoints on the screen - recalculate if data or windowSize changes.
    // With server bounds (progressive loading) the scale is fully determined
    // by the bounds and the window, and the centre is the server-computed
    // median (centroid on a stale server) — so the memo takes no data at
    // all. It used to depend on `data`, which changes on every streamed
    // commit: two O(n log n) sorts per commit to find the median, new
    // transform closures that forced every downstream colour/format pass to
    // rerun, and a moving centre that re-framed the view under the user.
    const scaleData = initialBounds ? EMPTY_DATA : data;
    const { transformX, transformY, centerX, centerY } = useMemo(() => {
        const bounds = initialBounds
            ? { xMin: initialBounds.x_min, xMax: initialBounds.x_max,
                yMin: initialBounds.y_min, yMax: initialBounds.y_max }
            : undefined;
        const center = initialBounds
            ? {
                  x: initialBounds.median_x ?? initialBounds.centroid_x,
                  y: initialBounds.median_y ?? initialBounds.centroid_y,
              }
            : undefined;
        const { transformX, transformY, centerX, centerY } =
            IS_MIRROR
                ? // The mock fills the free part of the screen: 5% side
                  // gutters, room for the tools / Ask above and the
                  // timeline (phone: keys + timeline) below.
                  createScaleFunctions(
                      scaleData,
                      windowSize,
                      (windowSize.width ?? 0) <= 700 ? 44 : Math.max(96, (windowSize.width ?? 0) * 0.1),
                      false,
                      bounds,
                      center,
                      (windowSize.width ?? 0) <= 700 ? 420 : 300
                  )
                : createScaleFunctions(scaleData, windowSize, padding, isMobileLandscape, bounds, center);
        return { transformX, transformY, centerX, centerY };
    }, [scaleData, windowSize, displayMode, isMobileLandscape, initialBounds]);

    // Re-center the view when the dataset or display mode changes. We must wait
    // for a valid windowSize first: useWindowSize starts at {undefined,
    // undefined} and only fills in after first paint, and centerX/centerY are
    // derived from it. The previous deps ([data.length, displayMode]) captured
    // the windowSize=0 (garbage-scale) center on mount and never corrected it
    // once the real size arrived — that was the persistent on-load offset, and
    // it masked every change to the center formula. We now also react to
    // windowSize / centerX / centerY, but a ref keyed by (displayMode,
    // data.length) re-centers only ONCE per dataset, so a later resize / panel
    // toggle won't reset the user's zoom/pan (the original "zoom bouncing"
    // concern that motivated excluding these deps).
    const centeredKeyRef = useRef<string | null>(null);
    useEffect(() => {
        // During progressive loading, the progressive zoom effect handles the viewport.
        if (initialBounds) return;

        if (!windowSize.width || !windowSize.height || data.length === 0) {
            return;
        }
        const key = `${displayMode}:${data.length}`;
        if (centeredKeyRef.current === key) return;
        centeredKeyRef.current = key;

        if (displayMode == DisplayModeOptions.ORGANIZED_GRID) {
            const { lapJVCenterX, lapJVCenterY } = getLapJVCenter(data);
            setViewState({
                ...initialViewState,
                target: [lapJVCenterX, lapJVCenterY, 0],
                zoom: computeZoomLevel(data),
            });
        } else {
            setViewState({
                ...initialViewState,
                target: [centerX, centerY, 0],
            });
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [windowSize.width, windowSize.height, data.length, displayMode, centerX, centerY]);

    // With stream_order paging, the first chunk already spans the full clipped
    // bounds, so frame the whole map at first paint instead of starting zoomed
    // into the centroid and animating out per chunk.
    useEffect(() => {
        if (!initialBounds) return;
        userHasInteractedRef.current = false;
        setViewState({
            ...initialViewState,
            target: [centerX, centerY, 0],
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [dataset.slug, initialBounds, centerX, centerY]);

    const calculateHighlightedBoundingBox = (highlightedIds, formattedData) => {
        if (!highlightedIds || highlightedIds.length === 0) return null;

        const points = formattedData.filter((data) =>
            highlightedIds.includes(data.id)
        );

        if (points.length === 0) return null;

        const xs = points.map((p) => p.x);
        const ys = points.map((p) => p.y);

        const [minX, maxX] = arrayExtent(xs);
        const [minY, maxY] = arrayExtent(ys);

        return { minX, maxX, minY, maxY };
    };


    const [hoveredObject, setHoveredObject] = useState(null);

    // Sticky sister expansion: the sister group whose individual chunks are
    // currently rendered as clickable points (all geometry modes). Set on
    // hovering any sister geometry (centroid / line / polygon / single
    // point); persists after the pointer leaves — so the chunks can actually
    // be reached and clicked — until ANOTHER group is hovered.
    const [expandedSisterId, setExpandedSisterId] = useState<string | null>(
        null
    );

    // Click-PINNED sister trajectory. Hover keeps moving expandedSisterId
    // (so crossing another line still previews it), but once a trajectory
    // is clicked the chunk-expansion layers lock onto it — otherwise the
    // expansion bounces to whatever line the pointer crosses on the way to
    // a chunk, making a selected trace impossible to inspect. The pin only
    // moves when ANOTHER trajectory is clicked.
    const [pinnedSisterId, setPinnedSisterId] = useState<string | null>(null);
    const effectiveExpandedSisterId = pinnedSisterId ?? expandedSisterId;

    // Layers that render individual datapoints (dot / title / thumbnail).
    // Hovering one of these lifts its color-by category to the top of the
    // legend; other layers (topics, sisters, polygons) don't participate.
    const isDatapointLayer = (layerId?: string): boolean =>
        layerId === 'data-layer' ||
        layerId === 'previews-layer' ||
        (layerId?.startsWith('thumbnail-layer-') ?? false);

    const handleHover = (info) => {
        // Sister geometry (centroid / lines / polygon / single point): record
        // the hover for highlighting AND stick-expand the group so its chunks
        // stay visible + clickable after the pointer leaves. The expansion
        // only moves when a DIFFERENT sister group is hovered.
        if (
            info &&
            info.object &&
            SISTER_GEOMETRY_LAYER_IDS.has(info.layer?.id ?? '')
        ) {
            setHoveredObject(info);
            setExpandedSisterId(String(info.object.id));
            setHoveredLegendKey(null); // group geometry isn't a datapoint
            return;
        }

        if (
            info &&
            info.object &&
            !isPointHidden(info.object) &&
            (!isTopicSelected || selectedObjectIds.has(info.object.id))
        ) {
            setHoveredObject(info); // Set hovered object for highlighting

            // Lift the hovered datapoint's category to the top of the legend.
            setHoveredLegendKey(
                isDatapointLayer(info.layer?.id)
                    ? getLegendKeyForPoint(info.object)
                    : null
            );
            // The tooltip comes from the DeckGL getTooltip prop below; this
            // handler used to re-set it through deck.setProps on every event.
        } else {
            // Suppress transient "no-object" hover events that fire while
            // the user is actively zooming — the picking buffer briefly
            // misses the still-under-cursor thumbnail as its geometry
            // shifts. Without this guard, scroll-zoom kills the hover
            // border. The ref clears on its own ~200 ms after the last
            // zoom change so steady-state mouse-off still clears hover.
            if (isZoomingRef.current) return;
            setHoveredObject(null); // Clear hover state
            setHoveredLegendKey(null); // Revert legend to its resting order
        }
    };

    // Hover handler for the expanded / selected sister CHUNK layers. Chunks
    // need none of handleHover's datapoint gating — hover just highlights
    // them (title/thumbnail hover layers key off the object id) WITHOUT
    // moving the expansion to another group. Kept referentially stable so
    // the chunk layer memos don't rebuild on every render (handleHover is a
    // fresh closure each render).
    const handleChunkHover = useCallback(
        (info: any) => {
            if (info && info.object) {
                setHoveredObject(info);
                setHoveredLegendKey(null);
            } else {
                if (isZoomingRef.current) return;
                setHoveredObject(null);
                setHoveredLegendKey(null);
            }
        },
        [setHoveredLegendKey]
    );

    const isTopicSelected = selectedObjectIds.size == 0 ? false : true;

    // Map cluster fields based on current view method
    const clusteringViewMethod = useVisualizationConfigStore((s) => s.clusteringViewMethod);

    // Fetch hierarchical cluster labels when HDBSCAN view is active. When a
    // concept projection is active, scope to the bracketing variant's reducer
    // so the on-map labels swap as the user drags the latent-manipulation slider.
    const _latentConceptIdViz = useLatentManipulationStore((s) => s.activeConceptId);
    const _latentKViz = useLatentManipulationStore((s) => s.kValue);
    const _latentVariantsViz = useLatentManipulationStore((s) => s.variants);
    const activeVariantReducerIdViz = useMemo(() => {
        return useLatentManipulationStore.getState().getActiveReducerId();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [_latentConceptIdViz, _latentKViz, _latentVariantsViz]);
    const { clusterLabels, hierarchyDepth } = useClusterLabels(
        dataset.id,
        clusteringViewMethod,
        clusteringViewMethod === 'hdbscan',
        atlasVersion,
        activeVariantReducerIdViz
    );

    const hierarchyZoomThresholds = useMemo(() => {
        if (hierarchyDepth === 0) return [] as number[];
        // Thresholds live in viewState.zoom space, where transformX/Y fit the
        // whole map to the window at zoom ≈ 0 and titles appear at
        // previewCutOff (3-16 by dataset size). The old anchor,
        // computeZoomLevel(data), measured the RAW coordinate range — a
        // number that varies with each dataset's arbitrary UMAP spread
        // (≈ 4 for a 10-unit-wide layout) — so sub-labels were gated at
        // title/thumbnail zoom depths where only a sliver of the map is in
        // view, and in practice never seen. Anchor at fixed view-space
        // zooms instead: first sub-level once the user has zoomed ~2.4x
        // into a region, deeper levels every 1.5 after.
        return Array.from({ length: hierarchyDepth }, (_, level) =>
            level === 0 ? -Infinity : 1.25 + (level - 1) * 1.5
        );
    }, [hierarchyDepth]);

    // Both derivations below are incremental over a growing `data` array:
    // a progressive-load commit appends rows, so only the appended rows are
    // mapped / formatted and the earlier output objects keep their identity
    // (which is what lets the dot layer upload only the new rows too). Any
    // other change — a colour map, the transform, a reorder — rebuilds.
    const mappedData = useIncrementalArrayMemo<Data, Data>(
        data,
        [clusteringViewMethod],
        (items) => mapClusterFields(items as Data[], clusteringViewMethod)
    );

    const formattedData = useIncrementalArrayMemo<Data, FormattedData>(
        mappedData,
        [
            colorMap,
            datasetColorMap,
            transformX,
            transformY,
            maxDate,
            groupByDataset,
            generatedProjects,
            useClusterTopic,
            useClustering,
            hybridColorMap,
            metadataValueMap,
            metadataColorMap,
            sizeByData,
            theme,
            colorByField,
            timelineMode,
            timelineValueMap,
        ],
        (items) =>
            createFormattedData(
                items as Data[],
                colorMap,
                datasetColorMap,
                transformX,
                transformY,
                maxDate,
                groupByDataset,
                generatedProjects,
                useClusterTopic,
                useClustering,
                hybridColorMap,
                metadataValueMap,
                metadataColorMap,
                sizeByData?.valueMap,
                sizeByData?.continuousRange,
                sizeByData?.uniqueDiscreteValues,
                theme,
                colorByField,
                timelineMode,
                timelineValueMap
            ),
        // Generated ideas are appended after the data rows, so an extended
        // output would interleave them — rebuild while any exist.
        generatedProjects.length === 0
    );

    // Inline Q&A citation click → focus + select that object, exactly like a
    // map point click. Resolve the point from formattedData (NOT the raw data
    // prop): formattedData carries the transformX/transformY-projected coords
    // and id = object_id, so onDataClick's camera fly-to lands on the rendered
    // dot. Using raw data here sent the camera to untransformed coordinates.
    // cursorSelected is forced true so the camera moves regardless of tool.
    useEffect(() => {
        if (focusObjectId == null) return;
        const point = formattedData.find((d) => d.id === focusObjectId);
        setFocusObjectId(null);
        if (!point) return;
        // When snap-to-grid is active the visible point is at its snapped
        // position, not point.x/point.y (UMAP). Pass the snapped target so
        // chat citations and topic-label pills fly to the on-screen
        // location of the document, not to its pre-snap UMAP slot.
        const flyTo = snapResult?.dataPositions.get(point.id);
        onDataClick(
            point as unknown as Data,
            viewState,
            setViewState,
            zoomToLevel,
            setSidebarObject,
            true,
            addSelected,
            addObjectToList,
            handleRemoveFromList,
            undefined,
            flyTo
        );
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [focusObjectId]);

    // Helper function to check if a point should be hidden based on selection
    // Handles both regular mode and hybrid multi-dataset mode
    const isPointHidden = useCallback((
        dataPoint: { id?: number; group: string; cluster_topic?: string; cluster?: number; dataset_id: number }
    ): boolean => {
        // When colorByField is a metadata column (author_name, source_file,
        // commit_sha, etc.) the legend's swatches are values from
        // metadataValueMap rather than the static group/cluster fields on
        // the point. Mirror the same lookup the color path uses so a
        // legend click actually filters those points. metadataValueMap is
        // keyed by object_id, which on a FormattedData point is carried in
        // `id` (createFormattedData sets id: item.object_id). The Legend
        // component uses this same negative check (`colorByField is none
        // of group/cluster_topic/cluster`) to decide metadata mode.
        const isMetadataMode =
            colorByField !== 'group' &&
            colorByField !== 'cluster_topic' &&
            colorByField !== 'cluster';

        // In hybrid mode (groupByDataset), check both dataset-level and category-level selections
        if (groupByDataset) {
            // Check if the entire dataset is hidden
            if (selectedGroups.has(dataPoint.dataset_id)) {
                return true;
            }
            // Check for composite key (dataset:category). Resolve the category
            // with the SAME helper the color path uses so a legend click filters
            // the points it actually recolored — including when
            // colorByField === 'group' while the clustering method is HDBSCAN.
            let category: string;
            if (isMetadataMode && metadataValueMap && dataPoint.id != null) {
                const v = metadataValueMap.get(dataPoint.id);
                category = v != null ? String(v) : '';
            } else {
                category = resolveDiscreteCategory(
                    dataPoint,
                    colorByField,
                    useClusterTopic,
                    useClustering
                );
            }
            const compositeKey = `${dataPoint.dataset_id}:${category}`;
            if (selectedGroups.has(compositeKey)) {
                return true;
            }
            return false;
        }

        // Regular mode - check based on colorByField
        if (isMetadataMode && metadataValueMap && dataPoint.id != null) {
            const v = metadataValueMap.get(dataPoint.id);
            return selectedGroups.has(v != null ? String(v) : '');
        }
        if (colorByField === 'group') {
            return selectedGroups.has(dataPoint.group);
        } else if (useClusterTopic) {
            return selectedGroups.has(dataPoint.cluster_topic || '');
        } else if (useClustering) {
            return selectedGroups.has(String(dataPoint.cluster));
        } else {
            return selectedGroups.has(dataPoint.group);
        }
    }, [colorByField, groupByDataset, selectedGroups, metadataValueMap, useClusterTopic, useClustering]);

    const [selectedTopics, setSelectedTopics] = useState<string[]>([]);

    useEffect(() => {
        if (qaSearchResults?.top_object_ids?.length > 0) {
            const boundingBox = calculateHighlightedBoundingBox(
                qaSearchResults.top_object_ids,
                formattedData
            );

            if (boundingBox) {
                const { minX, maxX, minY, maxY } = boundingBox;
                const centerX = (minX + maxX) / 2;
                const centerY = (minY + maxY) / 2;

                const width = maxX - minX;
                const height = maxY - minY;

                // Fit the cited points' bounding box into the viewport with
                // generous margin so ALL of them are visible — the old
                // `log2(1/max(w,h)) + 10` ignored the viewport and a magic
                // constant, so it zoomed PAST the points. x/y are in the
                // transformed coord space, which equals screen pixels at zoom 0,
                // so the zoom that fits `width` (px-at-zoom-0) into `vw` real px
                // (times a margin factor) is log2(vw * margin / width). Take the
                // tighter of the two axes, and cap so a single / tightly-packed
                // set keeps surrounding context instead of being slammed in.
                const vw = windowSize.width || window.innerWidth;
                const vh = windowSize.height || window.innerHeight;
                // Points occupy ~40% of the viewport, leaving context around
                // them and keeping them clear of the side panels (chat / legend)
                // that overlay the canvas edges.
                const MARGIN = 0.4;
                const FIT_MAX_ZOOM = 4;
                const safeW = Math.max(width, 1e-6);
                const safeH = Math.max(height, 1e-6);
                const fitZoom = Math.min(
                    Math.log2((vw * MARGIN) / safeW),
                    Math.log2((vh * MARGIN) / safeH)
                );
                const zoomFactor = Math.min(
                    Math.max(fitZoom, viewState.minZoom || -Infinity),
                    FIT_MAX_ZOOM,
                    viewState.maxZoom || Infinity
                );

                // Use Deck.gl's transitionInterpolator for smooth animation
                setViewState((prevState) => ({
                    ...prevState,
                    target: [centerX, centerY, 0],
                    zoom: zoomFactor,
                    transitionDuration: 1000, // 1 second
                    transitionInterpolator: new LinearInterpolator([
                        'target',
                        'zoom',
                    ]),
                }));
            }
        }
    }, [qaSearchResults, formattedData]);

    // Only render labels produced by the active labelling mode. Bottom-up
    // and top-down topics share one table and are positioned differently
    // (UMAP-transformed label embedding vs. cluster-member centroid), so the
    // unfiltered union puts labels far from the clusters they describe.
    // Untagged rows (legacy, pre-migration) match either mode; if nothing is
    // tagged for the active mode (e.g. a single-mode dataset viewed in the
    // other mode), fall back to showing everything — the pre-tag behavior.
    const modeFilteredTopics = useMemo(() => {
        const hasTagged = topics.some(
            (t) => t.extraction_method === labellingMethod
        );
        if (!hasTagged) return topics;
        return topics.filter(
            (t) =>
                !t.extraction_method ||
                t.extraction_method === labellingMethod
        );
    }, [topics, labellingMethod]);

    const formattedTopics = useMemo(
        () => createdFormattedTopics(modeFilteredTopics, true, transformX, transformY),
        [modeFilteredTopics, transformX, transformY, numTopics]
    );

    const formattedHierarchyLabels = useMemo(
        () => createFormattedHierarchyLabels(clusterLabels, transformX, transformY),
        [clusterLabels, transformX, transformY]
    );

    // During the progressive stream the point arrays change on every commit
    // (every 16–250 ms). The derivations below are O(n × hierarchy levels)
    // over the WHOLE dataset each time and only feed colouring that can lag
    // a second behind, so they fold ~1 commit/s while streaming and settle
    // on the final arrays once it stops (useThrottledValue passes through
    // when the interval is 0).
    const throttledData = useThrottledValue(data, isStreaming ? 1000 : 0);
    const throttledFormattedData = useThrottledValue(
        formattedData,
        isStreaming ? 1000 : 0
    );

    // Sub-cluster assignments: object_id → color key at each hierarchy level
    const subClusterAssignments = useMemo(
        () => computeSubClusterAssignments(throttledData, clusterLabels),
        [throttledData, clusterLabels]
    );

    // object_id → base cluster color (the color a point already carries when
    // coloring by cluster). Generated ideas (dataset_id === -1) reuse the 0..N
    // index space as their id, so exclude them to avoid colliding with real
    // object ids.
    const baseColorByObjectId = useMemo(() => {
        const m = new Map<number, Uint8Array>();
        for (const d of throttledFormattedData) {
            if (d.dataset_id === -1) continue;
            m.set(d.id, d.color);
        }
        return m;
    }, [throttledFormattedData]);

    // Color map for sub-cluster keys — derived from the base cluster colors so
    // un-subdivided points keep their exact legend color across zoom and only
    // genuinely subdivided sub-clusters get parent-hue shades.
    const subClusterColorMap = useMemo(
        () => buildSubClusterColorMap(subClusterAssignments, baseColorByObjectId),
        [subClusterAssignments, baseColorByObjectId]
    );

    // Snap-to-grid: compute non-overlapping positions when enabled
    // Quantize zoom to half-integer steps to avoid recomputing on every frame
    // Quantize to integer zoom levels (was 0.5 steps) so the snap-to-grid
    // recompute fires half as often during pan/zoom. computeSnapToGridPositions
    // is O(N · spiral-radius) ≈ O(N · √N) — ~150–300 ms on 7k items — and
    // recomputing on every 0.5-zoom tick was a major contributor to the
    // perceived lag when thumbnails + snap-to-grid were both on.
    const quantizedZoom = Math.round(viewState.zoom);
    // When thumbnails are force-visible the snap cell size is a fixed world
    // value (zoom-independent — see snapToGrid.ts), so hold the zoom input
    // constant. That keeps the snapped layout stable across zoom AND avoids
    // recomputing the O(N·√N) grid on every zoom tick, which was the main
    // source of lag with snap-to-grid + thumbnails both on.
    const snapZoom = forceThumbnailsVisible ? thumbnailCutOff : quantizedZoom;
    const snapResult = useMemo(() => {
        if (!snapToGrid) return null;
        return computeSnapToGridPositions(formattedData, forceThumbnailsVisible, snapZoom, thumbnailCutOff);
    }, [snapToGrid, formattedData, forceThumbnailsVisible, snapZoom, thumbnailCutOff]);

    // captures the visible features when the view changes and logs or updates the visible data in view
    useDebounce(
        () => {
            if (visualizationLoaded && visualizationRef.current) {
                const deck = visualizationRef.current.deck;
                // CPU viewport filter, NOT deck.pickObjects. The old
                // full-viewport GPU pick re-rendered every layer into the
                // picking buffer and synchronously read it back
                // (readPixels), stalling the main thread for hundreds of ms
                // one second after every pan/zoom step — a major part of the
                // perceived map lag on big datasets. The consumers
                // (lasso/box candidates, SummaryMap, remove-from-list) only
                // need "points inside the current viewport that pass the
                // timeline filter", which is an O(n) range check. The GPU
                // pick also dropped occluded points nondeterministically;
                // this includes them, which is strictly more complete.
                const viewports = (deck as any)?.getViewports?.();
                const vp = viewports && viewports[0];
                if (!vp || !vp.width || !vp.height) return;
                // unproject returns null when the view matrix can't be
                // inverted (a 0-size canvas, or no data yet so no bounds).
                const a = vp.unproject([0, 0]);
                const b = vp.unproject([vp.width, vp.height]);
                if (!a || !b) return;
                const [ax, ay] = a;
                const [bx, by] = b;
                if (![ax, ay, bx, by].every(Number.isFinite)) return;
                const xLo = Math.min(ax, bx);
                const xHi = Math.max(ax, bx);
                const yLo = Math.min(ay, by);
                const yHi = Math.max(ay, by);
                // Mirror the dot layer's GPU-side timeline filter
                // (DataFilterExtension discards these from picking too).
                const tMin = timelineRange?.min ?? -Infinity;
                const tMax = timelineRange?.max ?? Infinity;
                const snapPositions = snapResult?.dataPositions;
                const dataInView: FormattedData[] = [];
                for (const d of formattedData) {
                    // Snap-to-grid draws points at their snapped position;
                    // test where the point is actually rendered.
                    const pos = snapPositions?.get(d.id);
                    const px = pos ? pos[0] : d.x;
                    const py = pos ? pos[1] : d.y;
                    if (px < xLo || px > xHi || py < yLo || py > yHi) {
                        continue;
                    }
                    if (d.date < tMin || d.date > tMax) continue;
                    dataInView.push(d);
                }

                // If no QA search results (undefined or empty), reset colors
                // to their original state. The `!…?.length` guard also covers
                // the error path where qaSearchResults is reset.
                if (!qaSearchResults?.top_object_ids?.length) {
                    // console.log('No QA search results');
                    setDataInView(dataInView);
                } else {
                    const highlightIds = new Set(
                        qaSearchResults.top_object_ids
                    );
                    const filteredData = dataInView
                        .filter((project) => highlightIds.has(project.id))
                        .map((project) => {
                            let color;
                            if (useClusterTopic) {
                                color = colorMap.get(project.cluster_topic) || [
                                    0, 0, 0,
                                ];
                            } else if (useClustering) {
                                color = colorMap.get(
                                    String(project.cluster)
                                ) || [0, 0, 0];
                            } else {
                                color = colorMap.get(project.group) || [
                                    0, 0, 0,
                                ];
                            }
                            return {
                                ...project,
                                color, // Map color based on selected clustering method or use default
                                x: project.x,
                                y: project.y,
                                // FormattedData.date is already epoch-ms.
                                // (The old pick path fed it to Date.parse,
                                // which returns NaN for a number — a latent
                                // bug this typed path surfaced.)
                                date: project.date,
                            };
                        });

                    setDataInView(filteredData as FormattedData[]);
                }
            }
        },
        1000,
        // formattedData / snapResult / timelineRange are new triggers: the
        // recompute is cheap now, and previously dataInView silently went
        // stale after timeline or data changes until the next pan.
        [
            visualizationLoaded,
            visualizationRef,
            viewState,
            qaSearchResults,
            formattedData,
            snapResult,
            timelineRange,
        ]
    );

    // When Show Thumbnails is on but Snap to Grid is off, derive an
    // average inter-point distance from the formattedData bounding box —
    // sqrt(area / count) * SPACING, same shape as snapResult.cellSize.
    // Used by the thumbnail / title / placeholder layers to size icons
    // in WORLD units (so they shrink to a low-res tile-map view when
    // zoomed out and grow naturally as the user zooms in), matching the
    // snap-on paradigm. The thumbnails still sit at their UMAP positions
    // — overlap in dense clusters is unavoidable without snapping — but
    // the average-spacing sizing keeps a single thumbnail from eating
    // the whole screen at full zoom-out.
    const virtualCellSize = useMemo(() => {
        if (!forceThumbnailsVisible || snapToGrid || formattedData.length === 0) {
            return null;
        }
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (const d of formattedData) {
            if (d.x < minX) minX = d.x;
            if (d.y < minY) minY = d.y;
            if (d.x > maxX) maxX = d.x;
            if (d.y > maxY) maxY = d.y;
        }
        const w = Math.max(maxX - minX, 1e-6);
        const h = Math.max(maxY - minY, 1e-6);
        const SPACING = 1.3;
        return Math.sqrt((w * h) / formattedData.length) * SPACING;
    }, [forceThumbnailsVisible, snapToGrid, formattedData]);

    // How far the user may zoom out while snap-to-grid is on: just far enough to
    // frame the whole grid with a margin, and no further. Derived from the
    // fully-spread reference layout (zoom 0 — the largest the grid ever gets
    // after the treadmill clamp in computeItemSize), so the floor is stable as
    // the user zooms and bounds zoom-out (no zooming out indefinitely).
    const snapGridMinZoom = useMemo(() => {
        if (!snapToGrid || forceThumbnailsVisible || formattedData.length === 0)
            return null;
        const vw = windowSize.width;
        const vh = windowSize.height;
        if (!vw || !vh) return null;
        const ref = computeSnapToGridPositions(
            formattedData,
            false,
            0,
            thumbnailCutOff
        );
        let minX = Infinity,
            minY = Infinity,
            maxX = -Infinity,
            maxY = -Infinity;
        ref.dataPositions.forEach(([x, y]) => {
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
        });
        if (!isFinite(minX)) return null;
        // Data world units ≈ screen pixels at zoom 0, and pixels = world * 2^zoom,
        // so the zoom that fits the grid into the viewport is log2(viewport/grid).
        const gridW = Math.max(maxX - minX, 1e-6);
        const gridH = Math.max(maxY - minY, 1e-6);
        const MARGIN = 0.88; // ~12% gap between grid edge and screen edge
        const fitZoom = Math.min(
            Math.log2((vw * MARGIN) / gridW),
            Math.log2((vh * MARGIN) / gridH)
        );
        // Only lower the floor below the default when the grid actually overflows
        // the viewport; never raise it (don't restrict normal zoom-out when the
        // grid already fits). Clamp to a sane lower bound as a safety net.
        return Math.max(Math.min(fitZoom, initialViewState.minZoom), -10);
    }, [
        snapToGrid,
        forceThumbnailsVisible,
        formattedData,
        thumbnailCutOff,
        windowSize.width,
        windowSize.height,
    ]);

    // Apply the snap-to-grid zoom floor (and restore the default when off),
    // pulling the current zoom up to the floor if it sits below it.
    useEffect(() => {
        const targetMin =
            snapGridMinZoom != null ? snapGridMinZoom : initialViewState.minZoom;
        setViewState((vs) => {
            const clampedZoom = vs.zoom < targetMin ? targetMin : vs.zoom;
            if (vs.minZoom === targetMin && clampedZoom === vs.zoom) return vs;
            return { ...vs, minZoom: targetMin, zoom: clampedZoom };
        });
    }, [snapGridMinZoom]);

    // Dynamic maxZoom: cap the camera at "one thumbnail fills the viewport".
    // Previously maxZoom=40 let the user zoom infinitely past a focused
    // thumbnail with no useful detail to reveal. The cap is derived from the
    // same sizing formulas as the thumbnail layer so the calculus matches:
    //   - snap+force mode: icon is cellSize*thumbnailFill in world units. It
    //     fills the viewport when cellSize*fill*2^zoom ≈ viewportSize, i.e.
    //     zoom = log2(viewport / (cellSize*fill)).
    //   - all other modes: icon is sizeScale = 150 * 2^(extraZoom*0.6) px.
    //     It fills the viewport when extraZoom = log2(viewport/150)/0.6,
    //     so zoom = thumbnailCutOff + that.
    // Only applied when the dataset actually has thumbnails — for a
    // text-only dataset (no atlases) the "fill with a thumbnail" semantic
    // is meaningless, so keep the original generous default and don't
    // change how far those datasets can zoom into dense dot clusters.
    const computedMaxZoom = useMemo(() => {
        if (atlases.length === 0) return initialViewState.maxZoom;
        const viewport = Math.max(
            windowSize.width || 0,
            windowSize.height || 0,
            800
        );
        if (snapToGrid && forceThumbnailsVisible && snapResult && snapResult.cellSize > 0) {
            return Math.log2(viewport / (snapResult.cellSize * thumbnailFill));
        }
        // Force-on + snap-off: thumbnails are also sized in WORLD units
        // (against virtualCellSize), so the same "one cell fills the
        // viewport" cap applies. Without this the user could keep zooming
        // past the natural detail point even though thumbnails were
        // already screen-filling.
        if (forceThumbnailsVisible && virtualCellSize != null) {
            return Math.log2(viewport / (virtualCellSize * thumbnailFill));
        }
        return thumbnailCutOff + Math.log2(viewport / 150) / 0.6;
    }, [atlases.length, snapToGrid, forceThumbnailsVisible, snapResult, virtualCellSize, thumbnailCutOff, thumbnailFill, windowSize.width, windowSize.height]);

    useEffect(() => {
        setViewState((vs) => {
            const clampedZoom = vs.zoom > computedMaxZoom ? computedMaxZoom : vs.zoom;
            if (vs.maxZoom === computedMaxZoom && clampedZoom === vs.zoom) return vs;
            return { ...vs, maxZoom: computedMaxZoom, zoom: clampedZoom };
        });
    }, [computedMaxZoom]);

    const snappedTopics = useMemo(() => {
        if (!snapResult) return formattedTopics;
        return snapTopicPositions(
            formattedTopics,
            snapResult.dataPositions,
            snapResult.displacements,
            formattedData
        );
    }, [snapResult, formattedTopics, formattedData]);

    const snappedHierarchyLabels = useMemo(() => {
        if (!snapResult) return formattedHierarchyLabels;
        return snapHierarchyLabelPositions(
            formattedHierarchyLabels,
            snapResult.displacements,
            formattedData,
            subClusterAssignments
        );
    }, [snapResult, formattedHierarchyLabels, formattedData, subClusterAssignments]);

    // Lineage filter for the HDBSCAN hierarchy topic labels. When one or more
    // topic labels are selected, only labels on the same lineage (the
    // selected label(s) plus their ancestors and descendants) stay visible —
    // sibling / cousin branches are hidden. So selecting a parent topic shows
    // just its sub-topics, and selecting a sub-topic shows just its parent
    // topics. `null` = no active topic selection → show every label.
    //
    // Gated on `selectedTopics.length` so that selections made through other
    // interactions (e.g. clicking a centroid, which also fills
    // selectedObjectIds) don't hide the labels — only topic-label clicks do.
    // See ADR-062.
    const lineageLabelIds = useMemo(
        () =>
            enableTopicSelection && selectedTopics.length > 0
                ? computeLineageLabelIds(clusterLabels, selectedObjectIds)
                : null,
        [enableTopicSelection, selectedTopics, clusterLabels, selectedObjectIds]
    );

    // World position of the currently selected sidebar object (for connector line)
    const selectedPointWorldPos = useMemo(() => {
        if (!sidebarObject) return null;
        const point = formattedData.find((d) => d.id === sidebarObject.id);
        if (!point) return null;
        // Use snapped position if snap-to-grid is active
        if (snapResult) {
            const pos = snapResult.dataPositions.get(sidebarObject.id);
            if (pos) return { x: pos[0], y: pos[1] };
        }
        return { x: point.x, y: point.y };
    }, [sidebarObject, formattedData, snapResult]);

    // Auto-center: when a thumbnail fills most of the screen, smoothly center on it
    useEffect(() => {
        const thumbnailsShowing = forceThumbnailsVisible || viewState.zoom > thumbnailCutOff;
        const shouldAutoCenter = thumbnailsShowing && viewState.zoom > autoCenterThreshold;

        if (shouldAutoCenter && !autoCenteredRef.current) {
            const deck = visualizationRef.current?.deck;
            if (deck && formattedData.length > 0) {
                const viewports = (deck as any).getViewports?.();
                if (viewports && viewports.length > 0) {
                    const vp = viewports[0];
                    const screenCx = (windowSize.width || window.innerWidth) / 2;
                    const screenCy = (windowSize.height || window.innerHeight) / 2;
                    let closest: { x: number; y: number } | null = null;
                    let minDist = Infinity;

                    for (const d of formattedData) {
                        const wx = snapResult?.dataPositions?.get(d.id)?.[0] ?? d.x;
                        const wy = snapResult?.dataPositions?.get(d.id)?.[1] ?? d.y;
                        const [sx, sy] = vp.project([wx, wy]);
                        const dist = (sx - screenCx) ** 2 + (sy - screenCy) ** 2;
                        if (dist < minDist) {
                            minDist = dist;
                            closest = { x: wx, y: wy };
                        }
                    }

                    if (closest) {
                        autoCenteredRef.current = true;
                        // Cache the centered thumbnail so onViewStateChange
                        // can lock subsequent wheel-zoom ticks onto it
                        // (the controller adjusts target toward the cursor
                        // on each wheel tick, which silently drifts the
                        // focused thumbnail off-screen as the user keeps
                        // zooming in).
                        autoCenterTargetRef.current = [closest.x, closest.y];
                        setViewState((prev) => ({
                            ...prev,
                            target: [closest!.x, closest!.y, 0],
                            transitionDuration: 500,
                            transitionInterpolator: new LinearInterpolator(['target']),
                        }));
                    }
                }
            }
        } else if (!shouldAutoCenter) {
            autoCenteredRef.current = false;
            autoCenterTargetRef.current = null;
        }
    }, [viewState.zoom, formattedData, forceThumbnailsVisible, thumbnailCutOff, autoCenterThreshold, snapResult]);

    // Active hierarchy level based on current zoom. Once a deeper level is reached,
    // it stays sticky (never decreases) unless the user zooms all the way back out.
    const prevHierarchyLevelRef = useRef(0);
    const activeHierarchyLevel = useMemo(() => {
        if (hierarchyZoomThresholds.length === 0) return 0;
        const HYSTERESIS = 0.3;
        const prev = prevHierarchyLevelRef.current;

        // Allow full reset when zoomed way out
        const baseZoom = hierarchyZoomThresholds[1] ?? 0;
        if (prev > 0 && viewState.zoom < baseZoom - 1.0) {
            prevHierarchyLevelRef.current = 0;
            return 0;
        }

        let level = 0;
        for (let i = 0; i < hierarchyZoomThresholds.length; i++) {
            if (viewState.zoom >= hierarchyZoomThresholds[i]) {
                level = i;
            }
        }
        // Sticky: level can only increase, never decrease (except full reset above)
        const newLevel = Math.max(prev, level);
        // Upward hysteresis: don't jump up until clearly past threshold
        if (newLevel > prev && viewState.zoom < hierarchyZoomThresholds[newLevel] + HYSTERESIS) {
            return prev;
        }
        prevHierarchyLevelRef.current = newLevel;
        return newLevel;
    }, [viewState.zoom, hierarchyZoomThresholds]);

    // Sync sub-cluster state to the store so Legend can access it
    useEffect(() => {
        setActiveHierarchyLevel(activeHierarchyLevel);
    }, [activeHierarchyLevel, setActiveHierarchyLevel]);
    useEffect(() => {
        setSubClusterColorMap(subClusterColorMap);
    }, [subClusterColorMap, setSubClusterColorMap]);
    useEffect(() => {
        setSubClusterAssignments(subClusterAssignments);
    }, [subClusterAssignments, setSubClusterAssignments]);

    // Resolve the effective color for a data point, accounting for HDBSCAN sub-cluster
    // hierarchy at the current zoom level. Used by scatterplot, thumbnail, and preview layers.
    const resolveColor = useCallback((data: { id: number; color: Uint8Array }): [number, number, number] => {
        // Only let zoom-driven sub-cluster colors override the point's own
        // color when actually coloring by cluster. The Legend uses this same
        // gate, so when coloring by a metadata field (author_name, etc.) the
        // dots keep their legend color instead of silently turning into
        // sub-cluster hierarchy colors that match no legend swatch.
        if (colorByField === 'cluster' && clusteringViewMethod === 'hdbscan' && activeHierarchyLevel > 0 && subClusterAssignments.size > 0) {
            const levelMap = subClusterAssignments.get(activeHierarchyLevel);
            if (levelMap) {
                const subKey = levelMap.get(data.id);
                const subColor = subKey ? subClusterColorMap.get(subKey) : undefined;
                if (subColor) return [subColor[0], subColor[1], subColor[2]];
            }
        }
        return [data.color[0], data.color[1], data.color[2]];
    }, [colorByField, clusteringViewMethod, activeHierarchyLevel, subClusterAssignments, subClusterColorMap]);

    // Resolve the legend category key a datapoint belongs to, mirroring the
    // color/selection resolution in createFormattedData / isPointHidden so the
    // key matches an entry actually rendered in the legend.
    // Memoised (and declared after everything it reads) so it can feed the
    // dot layer's typed-array colour inputs without rebuilding them per render.
    const getLegendKeyForPoint = useCallback((dataPoint: {
        id?: number;
        group?: string;
        cluster_topic?: string;
        cluster?: number;
        dataset_id?: number;
    }): string | number | null => {
        // HDBSCAN hierarchy: when zoomed into a sub-cluster level the legend
        // lists sub-cluster label *text* (createSubClusterLegendMap), not the
        // top-level cluster id. Mirror resolveColor's gate and map the point's
        // per-level assignment (L{level}_{labelId}) back to that label's text.
        // (Only for the single-dataset list — the hybrid legend never renders
        // sub-cluster rows, so there the key stays "datasetId:category".)
        if (
            !groupByDataset &&
            colorByField === 'cluster' &&
            clusteringViewMethod === 'hdbscan' &&
            activeHierarchyLevel > 0 &&
            subClusterAssignments.size > 0 &&
            dataPoint.id != null
        ) {
            const subKey = subClusterAssignments
                .get(activeHierarchyLevel)
                ?.get(dataPoint.id);
            if (!subKey) return null;
            // Resolve against the key's own level: a point not subdivided at the
            // active level carries an ancestor key, and that ancestor's label is
            // what the legend lists for it. Outliers resolve to the "noise" row.
            return subKeyToLabel(subKey, clusterLabels ?? []);
        }

        const isMetadataMode =
            colorByField !== 'group' &&
            colorByField !== 'cluster_topic' &&
            colorByField !== 'cluster';

        let category: string;
        if (isMetadataMode) {
            if (!metadataValueMap || dataPoint.id == null) return null;
            const v = metadataValueMap.get(dataPoint.id);
            if (v == null) return null;
            category = String(v);
        } else if (colorByField === 'group') {
            category = dataPoint.group ?? '';
        } else if (useClusterTopic) {
            category = dataPoint.cluster_topic || '';
            // Noise points carry no topic; the legend lists them under "noise".
            if (!category && dataPoint.cluster === -1) category = NOISE_LABEL;
        } else if (useClustering) {
            category = String(dataPoint.cluster);
        } else {
            category = dataPoint.group ?? '';
        }

        // Hybrid (multi-dataset) legend keys are "datasetId:category" — but
        // only while the legend renders its hybrid rows; in metadata mode it
        // lists plain metadata values even with several datasets loaded.
        if (groupByDataset && !isMetadataMode && dataPoint.dataset_id != null) {
            return `${dataPoint.dataset_id}:${category}`;
        }
        return category;
    }, [
        groupByDataset,
        colorByField,
        clusteringViewMethod,
        activeHierarchyLevel,
        subClusterAssignments,
        clusterLabels,
        metadataValueMap,
        useClusterTopic,
        useClustering,
    ]);

    // Legend search: when the legend's search box is non-empty, only the
    // categories still listed keep their colour and every other point grays
    // out (the same treatment metadata filters / keyword search give their
    // non-matches). The colour getters and the dot layer's typed-array
    // builder (utils/pointBuffers.ts) ask this first, so the search
    // intersects with every other highlight rather than being overridden by
    // one — but a point that is already invisible (legend circle toggled off,
    // or outside a selected topic's members) stays invisible rather than
    // reappearing as gray.
    const isDimmedByLegendSearch = useCallback((dataPoint: {
        id?: number;
        group?: string;
        cluster_topic?: string;
        cluster?: number;
        dataset_id?: number;
    }): boolean =>
        legendSearchKeys !== null &&
        isOutsideLegendSearch(legendSearchKeys, getLegendKeyForPoint(dataPoint)),
    [legendSearchKeys, getLegendKeyForPoint]);


    // object_id → the color the point renders with under the ACTIVE color-by
    // setting (metadata column, cluster topic, cluster, group, hybrid — plus
    // HDBSCAN sub-cluster hierarchy shading via resolveColor). The sisters
    // view (centroids / lines / polygons and the expanded chunk points) reads
    // from this so its colors always match the legend, instead of re-deriving
    // from the dataset/group maps only — which left e.g. a metadata color-by
    // (success vs failure) rendering every sister line the same color.
    const sisterResolvedColorByObjectId = useMemo(() => {
        const m = new Map<number, Uint8Array>();
        // Only the sisters view reads this map — skip the O(n) resolve pass
        // (and the buildSisterData recompute it would trigger) elsewhere.
        if (displayMode !== DisplayModeOptions.SISTERS) return m;
        for (const fd of formattedData) {
            if (fd.dataset_id === -1) continue; // generated ideas reuse the id space
            const [r, g, b] = resolveColor(fd);
            m.set(fd.id, Uint8Array.from([r, g, b]));
        }
        return m;
        // resolveColor is a per-render closure; its inputs are listed instead.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [
        displayMode,
        formattedData,
        colorByField,
        clusteringViewMethod,
        activeHierarchyLevel,
        subClusterAssignments,
        subClusterColorMap,
    ]);

    // ---- QA-highlight document trace lines -----------------------------------
    // While a chat answer's map highlight is active (top_object_ids set) on the
    // normal map, only each document's FIRST chunk gets the full highlight (one
    // bright dot per document → easy counting); the document's chunks are
    // joined by a line in chunk order (first → last), colored by the majority
    // of the member dots' legend colors. Hovering ANY chunk of a highlighted
    // document lights up all of its chunks across every representation (dot /
    // title / thumbnail). Gated on `qaDocLineMode`; when the highlight clears
    // (or the display mode changes) the line layer returns null and the
    // highlight set falls back to the classic all-chunks behavior.

    // object_id → sister-group id, from the raw data rows (FormattedData does
    // not carry `sisters`).
    const sistersByObjectId = useMemo(() => {
        const m = new Map<number, number>();
        for (const item of data) {
            if (item.sisters != null) m.set(item.object_id ?? item.id, item.sisters);
        }
        return m;
    }, [data]);

    const qaDocLineMode =
        displayMode === DisplayModeOptions.TOPOLOGICAL_MAP &&
        (qaSearchResults?.top_object_ids?.length ?? 0) > 0;

    interface QaDocGroup {
        sisters: number;
        color: [number, number, number];
        title: string;
        count: number;
        firstId: number; // lowest object id = the document's first chunk
        memberIds: number[]; // in chunk order (ascending object id)
        positions: [number, number][]; // same order as memberIds
    }

    const qaDocGroups = useMemo<QaDocGroup[]>(() => {
        if (!qaDocLineMode) return [];
        const highlight = new Set(qaSearchResults.top_object_ids);
        const bySister = new Map<number, FormattedData[]>();
        for (const fd of formattedData) {
            if (!highlight.has(fd.id)) continue;
            const sid = sistersByObjectId.get(fd.id);
            if (sid == null) continue; // no sister group → atomic, stays a dot
            const list = bySister.get(sid);
            if (list) list.push(fd);
            else bySister.set(sid, [fd]);
        }
        const groups: QaDocGroup[] = [];
        bySister.forEach((members, sid) => {
            if (members.length < 2) return; // single chunk → atomic, no line
            // Chunk order: ascending object id — chunks are created in document
            // order, and the backend uses min-id as the document's
            // representative chunk under the same convention.
            members.sort((a, b) => a.id - b.id);
            // Positions match what the dots draw (snap-remapped when active),
            // so the line lands on the visible chunk positions.
            const positions = members.map((m): [number, number] => {
                const snapped = snapResult?.dataPositions.get(m.id);
                return snapped ? [snapped[0], snapped[1]] : [m.x, m.y];
            });
            // The line takes the MAJORITY color of its member dots under the
            // active color-by mode (resolveColor = legend color incl. hierarchy
            // shades / metadata coloring).
            const colorCounts = new Map<string, { c: [number, number, number]; n: number }>();
            for (const m of members) {
                const c = resolveColor(m);
                const k = `${c[0]},${c[1]},${c[2]}`;
                const e = colorCounts.get(k);
                if (e) e.n += 1;
                else colorCounts.set(k, { c, n: 1 });
            }
            let majority: [number, number, number] = resolveColor(members[0]);
            let bestN = 0;
            colorCounts.forEach(({ c, n }) => {
                if (n > bestN) {
                    majority = c;
                    bestN = n;
                }
            });
            groups.push({
                sisters: sid,
                color: majority,
                title: members[0].title,
                count: members.length,
                firstId: members[0].id,
                memberIds: members.map((m) => m.id),
                positions,
            });
        });
        return groups;
        // resolveColor is a per-render closure; its inputs are listed instead.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [
        qaDocLineMode,
        qaSearchResults?.top_object_ids,
        formattedData,
        sistersByObjectId,
        snapResult,
        colorByField,
        clusteringViewMethod,
        activeHierarchyLevel,
        subClusterAssignments,
        subClusterColorMap,
    ]);

    // Any chunk id of a multi-chunk highlighted document → its group, for the
    // hover-lights-the-whole-document behavior.
    const qaDocByObjectId = useMemo(() => {
        const m = new Map<number, QaDocGroup>();
        for (const g of qaDocGroups) for (const id of g.memberIds) m.set(id, g);
        return m;
    }, [qaDocGroups]);

    // The highlighted document currently under the cursor (hover of any of its
    // chunks, at any representation — dot, title, thumbnail).
    const qaHoveredDocGroup = useMemo<QaDocGroup | null>(() => {
        if (!qaDocLineMode) return null;
        const hid = hoveredObject?.object?.id;
        if (hid == null) return null;
        return qaDocByObjectId.get(hid) ?? null;
    }, [qaDocLineMode, hoveredObject?.object?.id, qaDocByObjectId]);

    // The ids that actually render highlighted. Classic behavior (all chunks)
    // outside the line mode; in line mode: each multi-chunk document shows only
    // its FIRST chunk (plus every single-chunk document), and hovering any
    // chunk of a document adds ALL of that document's chunks. null = no
    // highlight active.
    const qaHighlightSet = useMemo<Set<number> | null>(() => {
        const ids = qaSearchResults?.top_object_ids;
        if (!ids || ids.length === 0) return null;
        if (!qaDocLineMode || qaDocGroups.length === 0) return new Set(ids);
        const s = new Set<number>();
        for (const id of ids) {
            if (!qaDocByObjectId.has(id)) s.add(id); // single-chunk / sisterless
        }
        for (const g of qaDocGroups) s.add(g.firstId);
        if (qaHoveredDocGroup) {
            for (const id of qaHoveredDocGroup.memberIds) s.add(id);
        }
        return s;
    }, [qaSearchResults?.top_object_ids, qaDocLineMode, qaDocGroups, qaDocByObjectId, qaHoveredDocGroup]);

    // Primitive updateTrigger signature: changes whenever the effective
    // highlight set changes (including hover expansion), reliable through
    // composite-layer trigger forwarding.
    const qaHighlightSig = `${qaHighlightSet ? qaHighlightSet.size : -1}:${qaHoveredDocGroup?.sisters ?? -1}:${qaDocLineMode ? 1 : 0}`;

    // Publish a terse note to the chat panel. Cleared when inactive.
    const setQaDocHighlightNote = useSearchQAStore((s) => s.setQaDocHighlightNote);
    useEffect(() => {
        if (!qaDocLineMode || qaDocGroups.length === 0) {
            setQaDocHighlightNote(null);
            return;
        }
        const chunkCount = qaSearchResults?.top_object_ids?.length ?? 0;
        const highlight = new Set(qaSearchResults?.top_object_ids ?? []);
        // Distinct documents in the highlight: sister groups count once,
        // sisterless chunks count as one document each.
        const seenSisters = new Set<number>();
        let docCount = 0;
        highlight.forEach((oid) => {
            const sid = sistersByObjectId.get(oid);
            if (sid == null) {
                docCount += 1;
            } else if (!seenSisters.has(sid)) {
                seenSisters.add(sid);
                docCount += 1;
            }
        });
        setQaDocHighlightNote({
            docCount,
            linkedDocCount: qaDocGroups.length,
            chunkCount,
        });
    }, [qaDocLineMode, qaDocGroups, qaSearchResults?.top_object_ids, sistersByObjectId, setQaDocHighlightNote]);
    // ------------------------------------------------------------------------

    const [removedTopics, setRemovedTopics] = useState<Set<string>>(new Set());
    const [addedTopics, setAddedTopics] = useState<Record<string, any>>({});
    const { topicHierarchy, topicsGridData, maxWidthAtDepth, allTopics } =
        useLapJVOnTopics(
            formattedData,
            targetDatasetId,
            removedTopics,
            addedTopics,
            // Server-side O(n³)/full-embedding-scan work: only for the grid
            // mode, and only once every point is in (see useLapJV.ts).
            displayMode === DisplayModeOptions.ORGANIZED_GRID && !isStreaming
        );
    const bucketData = useMemo(() => {
        return createBucketData(
            topicHierarchy,
            throttledTimelineRange,
            maxWidthAtDepth,
            colorSchemes[selectedPalette]
        );
    }, [throttledTimelineRange, topicHierarchy, maxWidthAtDepth]);

    useEffect(() => {
        const newAllGroupNames = new Set(
            formattedData.map((data) => data.group)
        );
        setAllGroupNames(newAllGroupNames);
    }, [formattedData]);

    async function getJSONFromAPI<ResponseType>(
        url: string
    ): Promise<ResponseType> {
        const response = await fetch(url, { credentials: 'include' });
        const json = await response.json();
        return json;
    }

    const changeSelectedTopics = (text: string) => {
        let topic_id = null;

        // Find the topic ID based on the topic text
        for (const topic of topics) {
            if (topic.text === text) {
                topic_id = topic.topic_id;
                break;
            }
        }

        if (!topic_id) {
            console.error(`Topic with text "${text}" not found.`);
            return;
        }

        // map.topic_clicked telemetry — emit before the toggle so we can
        // report whether this click highlights the cluster or clears it.
        emitTelemetryEvent({
            name: 'map.topic_clicked',
            payload: {
                topic_id: String(topic_id),
                action: selectedTopics.includes(text) ? 'clear' : 'highlight',
                topic_name: text,
            },
        });

        // Toggle the selected topic
        setSelectedTopics((prevSelectedTopics) => {
            const newSelectedTopics = [...prevSelectedTopics];
            if (newSelectedTopics.includes(text)) {
                // Deselect the topic
                const index = newSelectedTopics.indexOf(text);
                newSelectedTopics.splice(index, 1);
            } else {
                // Select the topic
                newSelectedTopics.push(text);
            }
            return newSelectedTopics;
        });

        getJSONFromAPI<number[]>(BASE_URL + '/topic/' + topic_id).then(
            (object_ids) => {
                object_ids.forEach((id) => {
                    toggleSelectedObjectId(id);
                });
            }
        );
    };

    useEffect(() => {
        if (!enableTopicSelection) {
            setSelectedTopics([]);
            setSelectedObjectIds(new Set());
        }
    }, [enableTopicSelection]);

    // Note: contourData is kept for backwards compatibility but heatmapLayer is preferred
    // for real-time timeline scrubbing (GPU-accelerated)
    // Computed in a Web Worker (hooks/useContourData.ts): d3's marching
    // squares took ~300 ms per run at 100k points and ran inside this render
    // on every throttled scrub tick and colour change.
    const contourData = useContourData(
        throttledFormattedData,
        padding,
        throttledTimelineRange
    );

    // Painter's-order data for the dot layer. The Legend's drag handles let
    // the user reorder discrete legend entries (legendZOrder, topmost first);
    // deck.gl draws a layer's data in array order, so a stable O(n + k)
    // bucket pass puts bottom-of-legend categories first and the topmost
    // legend entry last — its points render above every other category.
    // Generated ideas (dataset_id === -1) keep their historical end-of-array
    // slot (always on top). Only the dot layer consumes this; formattedData
    // itself is left untouched so downstream memos don't recompute on reorder.
    const renderOrderedData = useMemo(() => {
        if (!legendZOrder || legendZOrder.length === 0) return formattedData;
        // Hybrid multi-dataset and continuous color scales have no
        // reorderable discrete legend entries.
        if (groupByDataset || colorByFieldType === 'continuous') {
            return formattedData;
        }
        const isMetadataMode =
            colorByField !== 'group' &&
            colorByField !== 'cluster_topic' &&
            colorByField !== 'cluster';
        const subClusterLevelMap =
            colorByField === 'cluster' &&
            clusteringViewMethod === 'hdbscan' &&
            activeHierarchyLevel > 0
                ? subClusterAssignments.get(activeHierarchyLevel)
                : undefined;
        // Mirrors the legend key each point resolves to (createFormattedData
        // for the base modes, createSubClusterLegendMap for hierarchy levels).
        const keyFor = (d: FormattedData): string => {
            if (subClusterLevelMap) {
                const subKey = subClusterLevelMap.get(d.id);
                if (subKey) return subKeyToLabel(subKey, clusterLabels);
            }
            if (isMetadataMode) {
                const v = metadataValueMap?.get(d.id);
                return v === undefined ? '' : String(v);
            }
            if (colorByField === 'group') return String(d.group ?? '');
            if (useClustering) return String(d.cluster ?? '');
            if (useClusterTopic) return String(d.cluster_topic ?? NOISE_LABEL);
            return String(d.group ?? '');
        };
        const priority = new Map<string, number>();
        legendZOrder.forEach((key, i) => priority.set(key, i));
        const buckets: FormattedData[][] = legendZOrder.map(() => []);
        const unranked: FormattedData[] = [];
        const generated: FormattedData[] = [];
        for (const d of formattedData) {
            if (d.dataset_id === -1) {
                generated.push(d);
                continue;
            }
            const p = priority.get(keyFor(d));
            if (p === undefined) unranked.push(d);
            else buckets[p].push(d);
        }
        // Plain loops, not ordered.push(...bucket): spreading a large bucket
        // as call args overflows the stack (same class of bug as the
        // Math.min(...arr) crashes fixed for 800k-point datasets).
        const ordered: FormattedData[] = unranked;
        for (let i = buckets.length - 1; i >= 0; i--) {
            const bucket = buckets[i];
            for (let j = 0; j < bucket.length; j++) ordered.push(bucket[j]);
        }
        for (const d of generated) ordered.push(d);
        return ordered;
    }, [
        formattedData,
        legendZOrder,
        groupByDataset,
        colorByFieldType,
        colorByField,
        clusteringViewMethod,
        activeHierarchyLevel,
        subClusterAssignments,
        clusterLabels,
        metadataValueMap,
        useClustering,
        useClusterTopic,
    ]);

    // ---- Dot layer attributes as typed arrays -----------------------------
    // Built once per change of their own inputs (utils/pointBuffers.ts) and
    // uploaded verbatim through data.attributes, instead of deck.gl calling a
    // JS accessor per point per attribute whenever an updateTrigger changes
    // (2 × 100k closure calls, each allocating a colour array, per highlight /
    // selection / colour change). The accessors below stay on the props: the
    // organized-grid layers spread these props over plain arrays and still
    // need them, and they document the colour rules the builders replicate.
    // Algorithmic Mirror: the HUD's picked cluster / Ask matches dim every
    // other dot (mock: 0.1 alpha), and "Mono" draws every dot in ink.
    const mirrorSelectedCluster = useMirrorMapStore((s) => s.selectedCluster);
    const mirrorMatchKeys = useMirrorMapStore((s) => s.matchKeys);
    const mirrorMono = useMirrorMapStore((s) => s.mono);
    const mirrorFocusIds = useMemo<ReadonlySet<number> | null>(() => {
        if (!IS_MIRROR) return null;
        if (!mirrorSelectedCluster && mirrorMatchKeys.size === 0) return null;
        const keys = mirrorSelectedCluster ? new Set([mirrorSelectedCluster]) : mirrorMatchKeys;
        const ids = new Set<number>();
        for (const d of throttledFormattedData) {
            const k = clusterKeyOf(d);
            if (k !== undefined && keys.has(k)) ids.add(d.id);
        }
        return ids;
    }, [mirrorSelectedCluster, mirrorMatchKeys, throttledFormattedData]);
    const dotBaseRadius = useMemo(
        () =>
            IS_MIRROR
                ? (windowSize.width ?? 1000) < 500
                    ? MIRROR_DOT_RADIUS_SMALL
                    : MIRROR_DOT_RADIUS
                : Math.min(10000 / Math.max(effectivePointCount, 1) + 6, 20),
        [effectivePointCount, windowSize.width]
    );
    const dotColorInputs = useMemo<PointColorInputs>(
        () => ({
            resolveColor:
                IS_MIRROR && mirrorMono ? () => [242, 242, 242] as const : resolveColor,
            isPointHidden,
            isDimmedByLegendSearch,
            qaHighlightSet,
            keywordMatchSet,
            objectsInListIds,
            metadataFilteredIds,
            selectedObjectIds,
            ...(IS_MIRROR ? { dimAlpha: MIRROR_DIM_ALPHA, focusIds: mirrorFocusIds } : {}),
        }),
        [
            resolveColor,
            isPointHidden,
            isDimmedByLegendSearch,
            qaHighlightSet,
            keywordMatchSet,
            objectsInListIds,
            metadataFilteredIds,
            selectedObjectIds,
            mirrorMono,
            mirrorFocusIds,
        ]
    );
    // Each buffer is an incremental fold over the point list: a progressive-
    // load commit appends rows, so the builder copies the previous buffer and
    // fills in only the appended rows (utils/incremental.ts decides when the
    // list merely grew). Any other change rebuilds the buffer in full.
    const dotPositions = useIncrementalFold<FormattedData, Float64Array>(
        renderOrderedData,
        [snapResult],
        (prev, points, from) =>
            buildPositions(points, snapResult?.dataPositions, prev ?? undefined, from)
    );
    const dotFillColors = useIncrementalFold<FormattedData, Uint8Array>(
        renderOrderedData,
        [dotColorInputs],
        (prev, points, from) => buildFillColors(points, dotColorInputs, prev ?? undefined, from)
    );
    const dotLineColors = useIncrementalFold<FormattedData, Uint8Array>(
        renderOrderedData,
        [dotColorInputs],
        (prev, points, from) => buildLineColors(points, dotColorInputs, prev ?? undefined, from)
    );
    const dotFilterValues = useIncrementalFold<FormattedData, Float32Array>(
        renderOrderedData,
        [],
        (prev, points, from) => buildFilterValues(points, prev ?? undefined, from)
    );
    const dotRadii = useIncrementalFold<FormattedData, Float32Array>(
        renderOrderedData,
        [dotBaseRadius],
        (prev, points, from) => buildRadii(points, dotBaseRadius, prev ?? undefined, from)
    );
    const dotLineWidths = useIncrementalFold<FormattedData, Float32Array>(
        renderOrderedData,
        [sidebarObject?.id],
        (prev, points, from) =>
            buildLineWidths(
                points,
                sidebarObject?.id,
                SELECTED_DOT_LINE_WIDTH,
                prev ?? undefined,
                from
            )
    );
    const dotData = useMemo(
        () =>
            createPointCloudData(renderOrderedData, {
                positions: dotPositions,
                fillColors: dotFillColors,
                lineColors: dotLineColors,
                filterValues: dotFilterValues,
                radii: dotRadii,
                lineWidths: dotLineWidths,
            }),
        [
            renderOrderedData,
            dotPositions,
            dotFillColors,
            dotLineColors,
            dotFilterValues,
            dotRadii,
            dotLineWidths,
        ]
    );

    const defaultDataLayerProps: ScatterplotLayerProps<FormattedData> =
        useMemo(() => {
            return {
                id: 'data-layer',
                data: dotData,
                // _dataDiff only sees plain arrays (the organized-grid layers
                // spread these props over one); the typed-array container
                // above is diffed by identity and its buffers are extended
                // incrementally on their own (see the dot buffer memos).
                _dataDiff: dotLayerDataDiff,
                pickable: true,
                onHover: handleHover,
                // GPU-side hover highlight: replaces the old hoveredObject
                // branch in getFillColor, which re-evaluated the color
                // attribute for every point on each hover event.
                autoHighlight: true,
                highlightColor: [255, 255, 255, 255],
                // Mirror: the mock's dots — platform colour at .85 (mono
                // ink at .5), growing on screen as zoom^0.4 from the fit.
                ...(IS_MIRROR
                    ? { radiusScale: Math.pow(2, 0.4 * Math.max(0, viewState.zoom)) }
                    : {}),
                opacity: IS_MIRROR ? (mirrorMono ? 0.5 : 0.85) : (() => {
                    // Ensure dots are always visible — clamp to at
                    // least 0.6 so they show at the initial zoom level.
                    const base = Math.max(0.6, viewState.zoom + 0.05);
                    // During a search-triggered zoom transition the
                    // animating zoom starts near 0, making dots nearly
                    // invisible.  Floor the opacity at the target zoom
                    // level so the dots stay visible throughout.
                    return searchResult !== undefined
                        ? Math.max(searchZoomToLevel + 0.05, base)
                        : base;
                })(),
                stroked: true,
                filled: true,
                getRadius: (data: FormattedData) => {
                    // Size against the final point count (effectivePointCount)
                    // so dots don't shrink chunk-by-chunk during progressive
                    // loading — they hold a stable size as the map zooms out.
                    const baseRadius = Math.min(
                        10000 / Math.max(effectivePointCount, 1) + 6,
                        20
                    );
                    if (data.sizeScale !== undefined) {
                        return baseRadius * data.sizeScale;
                    }
                    return baseRadius;
                },
                radiusUnits: 'pixels',
                lineWidthUnits: 'pixels',
                getPosition: (data: FormattedData) => {
                    if (snapResult) {
                        const pos = snapResult.dataPositions.get(data.id);
                        if (pos) return pos;
                    }
                    return [data.x, data.y];
                },
                getFillColor: (
                    data: FormattedData
                ): [number, number, number, number] => {
                    const [r, g, b] = resolveColor(data);
                    let color: [number, number, number, number] = [r, g, b, 255];

                    // 1. Legend search: non-matching categories gray out
                    // (hidden / topic-excluded points stay invisible).
                    if (isDimmedByLegendSearch(data)) {
                        const invisible =
                            isPointHidden(data) ||
                            (isTopicSelected && !selectedObjectIds.has(data.id));
                        return invisible ? [0, 0, 0, 0] : [213, 213, 213, 150];
                    }

                    // Hover highlight is handled by deck.gl's autoHighlight
                    // (GPU uniform) so hovering never triggers an 800k-point
                    // color-attribute recompute here.
                    // 2. If QA search results, keyword matches, or objectsInList is not empty
                    if (
                        qaHighlightSet !== null ||
                        keywordMatchSet !== null ||
                        objectsInList.size !== 0
                    ) {
                        const inQAResults =
                            qaHighlightSet !== null &&
                            qaHighlightSet.has(data.id);
                        const inKeywordMatches =
                            keywordMatchSet !== null &&
                            keywordMatchSet.has(data.id);
                        const inObjectsInList = objectsInListIds.has(data.id);

                        // Keep items in the QA/keyword search results or manually selected items colored
                        if (inQAResults || inKeywordMatches || inObjectsInList) {
                            return color;
                        }
                        // Gray out everything else
                        return [213, 213, 213, 213];
                    }

                    // 2.5. If metadata filters are active, gray out non-matching items
                    if (metadataFilteredIds !== null) {
                        if (!metadataFilteredIds.has(data.id)) {
                            return [213, 213, 213, 150]; // Gray out filtered items
                        }
                    }

                    // 3. If no QA search results but objectsInList is not empty, color only those in objectsInList
                    if (objectsInList.size > 0) {
                        return objectsInListIds.has(data.id)
                            ? color
                            : [213, 213, 213, 213];
                    } else if (isTopicSelected) {
                        const newOpacity =
                            selectedObjectIds.has(data.id) && !isPointHidden(data)
                                ? 255
                                : 0;
                        return [
                            data.color[0],
                            data.color[1],
                            data.color[2],
                            newOpacity,
                        ];
                    } else {
                        // Use isPointHidden helper for filtering
                        return isPointHidden(data) ? [0, 0, 0, 0] : color;
                    }
                },

                getLineColor: (data: FormattedData) => {
                    if (isTopicSelected) {
                        const newOpacity =
                            selectedObjectIds.has(data.id) && !isPointHidden(data)
                                ? 255
                                : 0;
                        return [newOpacity, newOpacity, newOpacity, newOpacity];
                    } else if (isPointHidden(data)) {
                        return [0, 0, 0, 0];
                    } else {
                        return resolveColor(data);
                    }
                },
                extensions: [new DataFilterExtension({ filterSize: 1 })] as any, //
                getFilterValue: (data: FormattedData) => data.date,
                filterRange: [
                    scatterFilterRange?.min ?? -Infinity,
                    scatterFilterRange?.max ?? Infinity,
                ],
                getLineWidth: (data: FormattedData) =>
                    data.id === sidebarObject?.id ? SELECTED_DOT_LINE_WIDTH : 0,
                visible: viewState.zoom < previewCutOff,
                onClick: (info, _) => {
                    // Mirror: a dot also picks its cluster for the HUD
                    // panel (mock: tap a cluster), without the panel's own
                    // camera move — the point fly-to below centres it.
                    if (IS_MIRROR && info.object && !isPointHidden(info.object)) {
                        const key = clusterKeyOf(info.object);
                        if (key) useMirrorMapStore.getState().selectCluster(key, false);
                    }
                    if (
                        !isPointHidden(info.object) &&
                        (!isTopicSelected ||
                            selectedObjectIds.size === 0 ||
                            selectedObjectIds.has(info.object.id))
                    ) {
                        const flyTo = snapResult?.dataPositions.get(info.object.id);
                        onDataClick(
                            info.object,
                            viewStateRef.current,
                            setViewState,
                            IS_MIRROR ? MIRROR_FOCUS_ZOOM : zoomToLevel,
                            setSidebarObject,
                            cursorSelected,
                            addSelected,
                            addObjectToList,
                            handleRemoveFromList,
                            undefined,
                            flyTo
                        );
                    }
                },
                updateTriggers: {
                    opacity: [viewState.zoom, searchResult],
                    getLineWidth: sidebarObject?.id,
                    // No formattedData.length here (nor in getRadius): a data
                    // change already invalidates every attribute, and with
                    // _dataDiff that invalidation is partial — a length
                    // trigger would force a full recompute on every commit.
                    filterRange: scatterFilterRange,
                    // deck.gl diffs each trigger element by identity, so every
                    // element here must be reference-stable across renders —
                    // an inline Array.from(...) forced a full 800k color
                    // recompute + GPU re-upload on EVERY render. Likewise
                    // hoveredObject (per hover event) and viewState (per
                    // pan/zoom frame) must never appear in these lists.
                    getFillColor: [
                        qaSearchResults,
                        qaHighlightSig,
                        selectedGroups,
                        selectedObjectIds,
                        objectsInListIds,
                        useClusterTopic,
                        useClustering,
                        metadataFilteredIds,
                        isDimmedByLegendSearch,
                        groupByDataset,
                        activeHierarchyLevel,
                        clusteringViewMethod,
                        subClusterColorMap,
                        colorByField,
                    ],
                    getLineColor: [
                        selectedGroups,
                        selectedObjectIds,
                        useClusterTopic,
                        useClustering,
                        activeHierarchyLevel,
                        clusteringViewMethod,
                        subClusterColorMap,
                        colorByField,
                    ],
                    // getRadius reads only effectivePointCount (bounds.total
                    // during streaming, else formattedData.length) and
                    // per-point sizeScale — viewState in this list re-uploaded
                    // the radius attribute for all 800k points on every
                    // pan/zoom frame.
                    getRadius: [
                        sizeByData,
                        effectivePointCount,
                    ],
                    getPosition: [snapResult],
                },
            };
        }, [
            formattedData,
            renderOrderedData,
            dotData,
            // The GPU timeline filter must follow the slider immediately; this
            // used to be rebuilt only as a side effect of other deps changing.
            scatterFilterRange,
            qaHighlightSet,
            atlases,
            setSidebarObject,
            sidebarObject?.id,
            // Depend on the zoom primitive, NOT the viewState object: the
            // object gets a new identity on every pan/zoom frame, which
            // rebuilt these 800k-point layer props per frame. Only zoom is
            // read here (opacity, visible); handlers use viewStateRef.
            viewState.zoom,
            // timelineRange removed - filterRange updates via updateTriggers for GPU filtering
            qaSearchResults,
            keywordMatchSet,
            selectedObjectIds,
            selectedTopics,
            objectsInList,
            objectsInListIds,
            selectedGroups,
            metadataFilteredIds,
            isDimmedByLegendSearch,
            searchResult,
            cursorSelected,
            addSelected,
            addObjectToList,
            handleRemoveFromList,
            previewCutOff,
            searchZoomToLevel,
            effectivePointCount,
            activeHierarchyLevel,
            clusteringViewMethod,
            subClusterAssignments,
            subClusterColorMap,
            snapResult,
            mirrorMono,
        ]);

    const cursorLayerIds = useRef<Set<string>>(new Set());

    // Build per-atlas icon mappings: one Record<string, IconMetadata> per atlas
    const iconMappingsPerAtlas = useMemo(() => {
        if (!atlasMetadata || !atlasMetadata.atlas_0) {
            return null;
        }

        const result: Array<Record<string, IconMetadata>> = [];

        for (let i = 0; i < atlases.length; i++) {
            const atlasKey = `atlas_${i}`;
            const entries = atlasMetadata[atlasKey];
            if (!entries) continue;

            const w = atlasWidths[i] ?? 2048;
            const h = atlasHeights[i] ?? 2048;
            const mapping: Record<string, IconMetadata> = {};

            for (const [key, metadata] of Object.entries(entries)) {
                const m = metadata as IconMetadata;
                mapping[key] = {
                    x: m.x * w,
                    y: m.y * h,
                    width: m.width * w,
                    height: m.height * h,
                    original_width: m.original_width,
                    original_height: m.original_height,
                };
            }

            // Every atlas needs a default entry (1x1 transparent pixel)
            if (!mapping['default']) {
                mapping['default'] = { x: 0, y: 0, width: 1, height: 1, original_width: 1, original_height: 1 };
            }

            result.push(mapping);
        }

        return result.length > 0 ? result : null;
    }, [atlasMetadata, atlasWidths, atlasHeights, atlases, formattedData]);

    // Legacy single mapping for dependency compatibility (union of all atlases)
    const iconMapping = iconMappingsPerAtlas ? iconMappingsPerAtlas[0] : null;

    const handleThumbnailClick = async (info) => {
        if (info.object) {
            setClickedItemIds((prev) => [...prev, info.object.id]); // Append clicked ID to array
        }

        if (isMetaKeyPressed || isCtrlKeyPressed) {
            try {
                const url = new URL(`${BASE_URL}/object/${info.object.id}`);

                const response = await fetch(url.toString(), {
                    method: 'GET',
                    headers: {
                        'Content-Type': 'application/json',
                    },
                    credentials: 'include',
                });

                if (!response.ok) {
                    throw new Error('Failed to fetch object data');
                }

                const objectData = await response.json();
                const filePath = objectData.link;

                if (filePath) {
                    setIsMetaKeyPressed(false);
                    setIsCtrlKeyPressed(false);
                } else {
                    console.error('File path is not defined.');
                }
            } catch (error) {
                console.error('Error fetching object data:', error);
            }
        } else {
            if (
                !isPointHidden(info.object) &&
                (selectedObjectIds.size === 0 ||
                    selectedObjectIds.has(info.object.id))
            ) {
                // Snap-to-grid puts the visible icon at a different position
                // than item.x/item.y. Pass the snapped pos so the camera flies
                // to where the user actually clicked.
                const flyTo = snapResult?.dataPositions.get(info.object.id);
                onDataClick(
                    info.object,
                    viewState,
                    setViewState,
                    zoomToLevel,
                    setSidebarObject,
                    cursorSelected,
                    addSelected,
                    addObjectToList,
                    handleRemoveFromList,
                    undefined,
                    flyTo
                );
            }
        }
    };
    



const {
    polygonDataArray,
    singleLinesArray,
    singlePointsArray,
} = useMemo(
    () =>
        // Only the sisters view reads these; skip the O(n) group pass (and
        // every memo downstream of it) on every colour change elsewhere.
        displayMode === DisplayModeOptions.SISTERS
            ? buildSisterData(
                  data,
                  transformX,
                  transformY,
                  colorMap,
                  datasetColorMap,
                  useClustering,
                  sisterResolvedColorByObjectId
              )
            : EMPTY_SISTER_DATA,
    [
        displayMode,
        data,
        transformX,
        transformY,
        colorMap,
        datasetColorMap,
        useClustering,
        sisterResolvedColorByObjectId,
    ]
);

// Sister group id (as string) → that group's raw data rows in CHUNK ORDER
// (ascending object id — the same convention the backfill and the QA
// doc-trace lines use; the /data endpoint's row order is not guaranteed,
// and an out-of-order member list makes the aligned layout's paths zigzag
// backward in x). Mirrors buildSisterData's id derivation (sisterless
// items become single_<oid>), so any geometry's `id` resolves to its
// member chunks.
const sisterMembersByGroupId = useMemo(() => {
    const m = new Map<string, Data[]>();
    if (displayMode !== DisplayModeOptions.SISTERS) return m;
    for (const item of data) {
        const sid =
            item.sisters != null
                ? String(item.sisters)
                : `single_${item.object_id || item.id}`;
        const arr = m.get(sid);
        if (arr) arr.push(item);
        else m.set(sid, [item]);
    }
    m.forEach((arr) =>
        arr.sort((a, b) => (a.object_id ?? a.id) - (b.object_id ?? b.id))
    );
    return m;
}, [data, displayMode]);

// A stale expansion/pin from another display/geometry mode shouldn't pop
// back up when the user returns to the sisters view.
useEffect(() => {
    setExpandedSisterId(null);
    setPinnedSisterId(null);
}, [displayMode, geometryMode]);

// Open a sister chunk in the sidebar exactly like a normal datapoint click.
// The item passed to onDataClick carries the RENDERED (transformed) coords
// so the camera fly-to lands on the visible point, and id = object_id (what
// /object/{id} expects). cursorSelected is forced true so clicking a chunk
// always inspects it, regardless of the active tool.
const inspectSisterChunk = useCallback(
    // positionOverride: the RENDERED coords when the chunk isn't drawn at
    // its transformed UMAP position (the aligned layout).
    (item: Data, positionOverride?: [number, number]) => {
        const [px, py] = positionOverride ?? [
            transformX(item.x),
            transformY(item.y),
        ];
        onDataClick(
            {
                ...item,
                id: item.object_id ?? item.id,
                x: px,
                y: py,
            } as Data,
            viewState,
            setViewState,
            zoomToLevel,
            setSidebarObject,
            true,
            addSelected,
            addObjectToList,
            handleRemoveFromList,
            undefined,
            undefined
        );
    },
    // Stable across hover-driven renders (viewState only changes on
    // pan/zoom), so the chunk layer memos don't rebuild per mousemove.
    [
        transformX,
        transformY,
        viewState,
        setViewState,
        setSidebarObject,
        addSelected,
        addObjectToList,
        handleRemoveFromList,
    ]
);

const sisterCentroids = useMemo<SisterCentroid[]>(() => {
    const centroids: SisterCentroid[] = [];

    // Use polygons, multi-point lines, AND single points
    // Single points are included so they show up in centroid mode
    const sources = [...polygonDataArray, ...singleLinesArray, ...singlePointsArray];

    for (const item of sources) {
        const n = item.path.length;
        if (n === 0) continue;

        let avgX: number;
        let avgY: number;

        if (n === 1) {
            // For single points, the centroid is the point itself
            [avgX, avgY] = item.path[0];
        } else {
            // For multi-point groups, compute average
            let sumX = 0;
            let sumY = 0;

            for (const [x, y] of item.path) {
                sumX += x;
                sumY += y;
            }

            avgX = sumX / n;
            avgY = sumY / n;
        }

        centroids.push({
            id: item.id,
            x: avgX,
            y: avgY,
            color: item.color,
            title: item.title,
            group: item.group,
            dataset_id: item.dataset_id,
            date: item.date,
            cluster: item.cluster,
        });
    }

    return centroids;
}, [polygonDataArray, singleLinesArray, singlePointsArray]);


const sisterCentroidLayer = useMemo(() => {
    if (sisterCentroids.length === 0) return null;

    return new ScatterplotLayer({
        id: 'sister-centroid-layer',
        data: sisterCentroids,
        pickable: true,
        opacity: 0.9,
        radiusUnits: 'pixels',
        getRadius: 8,
        stroked: true,
        lineWidthUnits: 'pixels',
        getLineWidth: 1,

        getPosition: (d: SisterCentroid) => [d.x, d.y],
        getFillColor: (d: SisterCentroid) => [
            d.color[0],
            d.color[1],
            d.color[2],
            255,
        ],
        getLineColor: [0, 0, 0, 255],

        onHover: handleHover,
        // optional: click to open sidebar like other points
        onClick: (info) => {
            if (!info.object) return;
            const obj = info.object as SisterCentroid;
            const centroidSistersId = Number(obj.id);
            
            // Toggle selection of this centroid
            if (selectedObjectIds.has(centroidSistersId)) {
                const newSet = new Set<number>();
                selectedObjectIds.forEach(id => {
                    if (id !== centroidSistersId) {
                        newSet.add(id);
                    }
                });
                setSelectedObjectIds(newSet);
            } else {
                const newSet = new Set<number>(selectedObjectIds);
                newSet.add(centroidSistersId);
                setSelectedObjectIds(newSet);
            }
            
            // you can adapt this to your existing onDataClick logic if you want
            setSidebarObject({
                // minimal example: pass through what you need
                id: centroidSistersId,
                title: obj.title,
                // ...rest of FullData if you want to wire it fully
            } as any);
        },

        updateTriggers: {
            getPosition: [sisterCentroids],
            getFillColor: [sisterCentroids],
        },
    });
}, [sisterCentroids, viewState.zoom, handleHover, setSidebarObject, selectedObjectIds, setSelectedObjectIds]);

// Chunks of the sticky-expanded sister group — rendered in ALL geometry
// modes and pickable, so each chunk can be clicked and inspected in the
// sidebar. Replaces the old hover-only layer (pickable: false), whose
// points vanished as soon as the pointer left the centroid — before a
// chunk could ever be reached.
const expandedSisterPointsLayer = useMemo(() => {
    if (!effectiveExpandedSisterId) return null;
    const members = sisterMembersByGroupId.get(effectiveExpandedSisterId);
    if (!members || members.length === 0) return null;

    const defaultColor = Uint8Array.from([255, 200, 200]);
    const points = members.map((item) => ({
        id: item.object_id ?? item.id,
        item,
        x: transformX(item.x),
        y: transformY(item.y),
        title: item.title,
        color:
            sisterResolvedColorByObjectId.get(item.object_id ?? item.id) ||
            datasetColorMap.get(item.dataset_id) ||
            colorMap.get(item.group) ||
            defaultColor,
    }));

    return new ScatterplotLayer({
        id: 'expanded-sister-points-layer',
        parameters: { depthTest: false },
        data: points,
        pickable: true,
        opacity: 0.8,
        radiusUnits: 'pixels',
        getRadius: 6,
        stroked: true,
        lineWidthUnits: 'pixels',
        getLineWidth: 2,
        getPosition: (d) => [d.x, d.y],
        getFillColor: (d) => [d.color[0], d.color[1], d.color[2], 255],
        getLineColor: [255, 255, 0, 255], // Yellow outline to match polygon hover
        onHover: handleChunkHover,
        onClick: (info) => {
            const chunk = (info?.object as { item?: Data })?.item;
            if (chunk) inspectSisterChunk(chunk);
        },
    });
}, [
    effectiveExpandedSisterId,
    sisterMembersByGroupId,
    sisterResolvedColorByObjectId,
    transformX,
    transformY,
    colorMap,
    datasetColorMap,
    handleChunkHover,
    inspectSisterChunk,
]);

// Spoke lines joining the expanded group's chunks to its centroid. Only
// rendered in centroid mode — in lines/polygons modes the group geometry
// itself already connects the chunks.
const expandedSisterLinesLayer = useMemo(() => {
    if (!effectiveExpandedSisterId) return null;
    const members = sisterMembersByGroupId.get(effectiveExpandedSisterId);
    if (!members || members.length < 2) return null;
    const centroid = sisterCentroids.find(
        (c) => c.id === effectiveExpandedSisterId
    );
    if (!centroid) return null;

    const defaultColor = Uint8Array.from([255, 200, 200]);
    const lines = members.map((item) => ({
        path: [
            [transformX(item.x), transformY(item.y)],
            [centroid.x, centroid.y],
        ],
        color:
            sisterResolvedColorByObjectId.get(item.object_id ?? item.id) ||
            datasetColorMap.get(item.dataset_id) ||
            colorMap.get(item.group) ||
            defaultColor,
    }));

    return new PathLayer({
        id: 'expanded-sister-lines-layer',
        data: lines,
        pickable: false,
        widthUnits: 'pixels', // Use pixels so lines retain size when zooming
        getPath: (d) => d.path,
        getColor: (d) => [d.color[0], d.color[1], d.color[2], 150], // Semi-transparent
        getWidth: 2, // Thicker lines (2 pixels) to match other line layers
        opacity: 0.5,
    });
}, [
    effectiveExpandedSisterId,
    sisterMembersByGroupId,
    sisterCentroids,
    sisterResolvedColorByObjectId,
    transformX,
    transformY,
    colorMap,
    datasetColorMap,
]);

// ---- QA-highlight document trace-line layer (normal map only) -------------
// One polyline per multi-chunk document in the active QA highlight, joining
// its chunks with straight segments in chunk order (first → last). Colored by
// the majority of the member dots' legend colors; the hovered document's
// trace draws thicker. Non-pickable and drawn UNDER the dots so every chunk
// stays hoverable/clickable as usual.
const qaDocLineLayer = useMemo(() => {
    if (!qaDocLineMode || qaDocGroups.length === 0) return null;
    return new PathLayer({
        id: 'qa-doc-line-layer',
        data: qaDocGroups,
        pickable: false,
        widthUnits: 'pixels',
        getWidth: (d: QaDocGroup) =>
            qaHoveredDocGroup && d.sisters === qaHoveredDocGroup.sisters ? 3.5 : 2,
        jointRounded: true,
        capRounded: true,
        getPath: (d: QaDocGroup) => d.positions,
        getColor: (d: QaDocGroup) => [d.color[0], d.color[1], d.color[2], 200],
        updateTriggers: {
            getWidth: [qaHoveredDocGroup?.sisters],
        },
    });
}, [qaDocLineMode, qaDocGroups, qaHoveredDocGroup?.sisters]);
// ----------------------------------------------------------------------------

// ---- Conversation lines (mail landscapes; ADR-082 addendum) ----------------
// Every message of a conversation carries the same `sisters` id and is placed
// by the conversation so far, so joining them oldest → newest traces the
// thread across the map. Built ~1/s while the stream runs (throttled inputs)
// and only for a dataset whose sisters ARE conversations; drawn under the
// dots, never pickable, and filtered by the timeline like the dots (a
// segment shows while both of its messages do).
const threadsOn =
    showThreads &&
    isThreadDataset(dataset) &&
    displayMode === DisplayModeOptions.TOPOLOGICAL_MAP;
const threadOfObject = useMemo(() => {
    const m = new Map<number, number>();
    if (!threadsOn) return m;
    for (const item of throttledData) {
        if (item.sisters != null) m.set(item.object_id ?? item.id, item.sisters);
    }
    return m;
}, [threadsOn, throttledData]);
const threadLines = useMemo(
    () =>
        threadsOn && threadOfObject.size > 0
            ? buildThreadSegments(throttledFormattedData, threadOfObject, (p) => {
                  const snapped = snapResult?.dataPositions.get(p.id);
                  return snapped ? [snapped[0], snapped[1]] : undefined;
              })
            : EMPTY_THREAD_LINES,
    [threadsOn, threadOfObject, throttledFormattedData, snapResult]
);
const threadFilterRange = useMemo(() => {
    const range = [scatterFilterRange?.min ?? -Infinity, scatterFilterRange?.max ?? Infinity];
    return [range, range];
}, [scatterFilterRange]);
const threadLinesLayer = useMemo(() => {
    if (threadLines.segments.length === 0) return null;
    return new LineLayer({
        id: 'thread-lines-layer',
        data: threadLines.segments,
        pickable: false,
        widthUnits: 'pixels',
        getWidth: THREAD_LINE_WIDTH,
        getSourcePosition: (d: ThreadSegment) => d.source,
        getTargetPosition: (d: ThreadSegment) => d.target,
        getColor: IS_FILESCAPE || theme !== 'dark' ? THREAD_INK_LIGHT : THREAD_INK_DARK,
        extensions: [new DataFilterExtension({ filterSize: 2 })] as any,
        getFilterValue: (d: ThreadSegment) => d.dates,
        filterRange: threadFilterRange,
    } as any);
}, [threadLines, threadFilterRange, theme]);
// The thread of the message under the cursor, else of the selected one:
// heavier, in each message's own colour, fading in from the first message so
// the direction reads.
const focusThreadId = threadsOn
    ? threadOfObject.get(hoveredObject?.object?.id) ?? threadOfObject.get(sidebarObject?.id as number)
    : undefined;
const threadFocusLayer = useMemo(() => {
    const segments = focusThreadId != null ? threadLines.byThread.get(focusThreadId) : undefined;
    if (!segments || segments.length === 0) return null;
    return new LineLayer({
        id: 'thread-focus-layer',
        data: segments,
        pickable: false,
        widthUnits: 'pixels',
        getWidth: THREAD_FOCUS_WIDTH,
        getSourcePosition: (d: ThreadSegment<FormattedData>) => d.source,
        getTargetPosition: (d: ThreadSegment<FormattedData>) => d.target,
        getColor: (d: ThreadSegment<FormattedData>) => {
            const c = resolveColor(d.to);
            return [c[0], c[1], c[2], focusAlpha(d)];
        },
        extensions: [new DataFilterExtension({ filterSize: 2 })] as any,
        getFilterValue: (d: ThreadSegment<FormattedData>) => d.dates,
        filterRange: threadFilterRange,
    } as any);
}, [focusThreadId, threadLines, threadFilterRange, resolveColor]);
// ----------------------------------------------------------------------------

const sisterLinesAllLayer = useMemo(() => {
  const multiPointGroups = [...polygonDataArray, ...singleLinesArray];

  if (multiPointGroups.length === 0) return null;

  return new PathLayer({
    id: 'sister-lines-all-layer',
    data: multiPointGroups,
    widthUnits: 'pixels',  // Use pixels so lines retain size when zooming
    getWidth: 2,  // Thicker lines (2 pixels)
    pickable: true,
    onHover: handleHover,
    // Click also expands the group's chunks (hover already does; this
    // covers touch and precise clicks).
    onClick: (info) => {
      const group = info?.object as Polygondata | undefined;
      if (group) {
        setExpandedSisterId(String(group.id));
        setPinnedSisterId(String(group.id)); // click pins the expansion
      }
    },
    opacity: viewState.zoom > 0 ? (viewState.zoom + 0.05) / 5 : 0.01,
    stroked: true,
    getPath: (d: Polygondata) => d.path,
    getColor: (d: Polygondata) => d.color,
  });
}, [polygonDataArray, singleLinesArray, viewState.zoom, handleHover]);


const sisterPolygonLayer = useMemo(() => {
  if (polygonDataArray.length === 0) return null;

  return new PolygonLayer({
    id: 'sister-polygon-layer',
    data: polygonDataArray,
    pickable: true,
    onHover: handleHover,
    onClick: (info) => {
      const group = info?.object as Polygondata | undefined;
      if (group) {
        setExpandedSisterId(String(group.id));
        setPinnedSisterId(String(group.id)); // click pins the expansion
      }
    },
    lineWidthUnits: 'pixels',
    getLineWidth: (d: Polygondata) => {
      // Thicker line when hovered for better visibility
      return hoveredObject?.object?.id === d.id ? 3 : 1;
    },
    stroked: true,
    filled: true,
    opacity: 0.4, // Lower opacity so overlapping polygons show darker boundaries
    getFillColor: (d: Polygondata) => d.color,
    getLineColor: (d: Polygondata) => {
      // Bright yellow outline when hovered, otherwise dark outline
      if (hoveredObject?.object?.id === d.id) {
        return [255, 255, 0, 255]; // Bright yellow (RGB + alpha)
      }
      return [0, 0, 0, 180]; // Dark outline with some transparency
    },
    getPolygon: (d: Polygondata) => polygonHull(d.path),
    updateTriggers: {
      getLineColor: [hoveredObject],
      getLineWidth: [hoveredObject],
    },
  });
}, [polygonDataArray, handleHover, hoveredObject]);

const sisterTwoPointLineLayer = useMemo(() => {
  if (singleLinesArray.length === 0) return null;

  return new PathLayer({
    id: 'sister-two-point-line-layer',
    data: singleLinesArray,
    widthUnits: 'pixels',  // Use pixels so lines retain size when zooming
    getWidth: 2,  // Thicker lines (2 pixels)
    pickable: true,
    onHover: handleHover,
    onClick: (info) => {
      const group = info?.object as Polygondata | undefined;
      if (group) {
        setExpandedSisterId(String(group.id));
        setPinnedSisterId(String(group.id)); // click pins the expansion
      }
    },
    stroked: true,
    getPath: (d: Polygondata) => d.path,
    getColor: (d: Polygondata) => d.color,
  });
}, [singleLinesArray, handleHover]);


const sisterSinglePointsLayer = useMemo(() => {
  if (singlePointsArray.length === 0) return null;

  return new ScatterplotLayer({
    id: 'sister-single-points-layer',
    data: singlePointsArray,
    pickable: true,
    opacity: 0.9,
    radiusUnits: 'pixels',
    getRadius: 6,
    stroked: true,
    lineWidthUnits: 'pixels',
    getLineWidth: 1,
    getPosition: (d: Polygondata) => d.path[0], // only one point
    getFillColor: (d: Polygondata) => [
      d.color[0],
      d.color[1],
      d.color[2],
      255,
    ],
    getLineColor: [0, 0, 0, 255],
    onHover: handleHover,
    // A single-point group IS its one chunk — clicking it inspects that
    // chunk directly.
    onClick: (info) => {
      const group = info?.object as Polygondata | undefined;
      if (!group) return;
      const member = sisterMembersByGroupId.get(String(group.id))?.[0];
      if (member) inspectSisterChunk(member);
    },
  });
}, [singlePointsArray, handleHover, sisterMembersByGroupId, inspectSisterChunk]);


// ---- Aligned (DTW) sisters geometry ---------------------------------------
// Shared-baseline trajectory layout. ALL trajectories overlay a single
// baseline rail: x = the chunk's normalized position within its trajectory
// (traj_step, falling back to chunk index) and y = how much MORE the chunk
// deviates from the success spine than a TYPICAL chunk does at that stage —
// a robust z-score of traj_deviation against the per-step-bin median/MAD.
// The z-normalization matters on real data: the spine is a mean over many
// diverse trajectories, so every chunk carries a large constant cosine
// "noise floor" that would otherwise render as a solid woolly band. Against
// the per-stage typical value, normal chunks genuinely hug the baseline and
// only true outliers rise. Outcomes are NOT pre-separated into bands — the
// legend color marks them, and any separation between populations emerges
// from the deviation signal itself (the comparison the view exists to
// show). Semi-transparent strokes keep hundreds of overlaid trajectories
// readable, with the most deviant drawn last (on top); hovering or clicking
// a trajectory draws it opaque with enlarged, clickable chunks.
interface AlignedChunk {
    id: number;
    item: Data;
    group: string; // trajectory (sister group) key
    x: number;
    y: number;
    title: string;
    color: Uint8Array;
    sizeScale: number; // Size By multiplier, same as the dot layer
}
interface AlignedTrajectory {
    id: string;
    path: [number, number][];
    color: Uint8Array;
    title: string;
    meanDeviation: number;
}

const alignedLayout = useMemo(() => {
    if (
        displayMode !== DisplayModeOptions.SISTERS ||
        geometryMode !== 'aligned' ||
        sisterMembersByGroupId.size === 0
    ) {
        return null;
    }

    // World extent from the rendered (transformed) datapoint positions so
    // the aligned layout occupies the same camera frame as the map. The
    // same pass indexes each object's FormattedData row — the source of
    // truth for legend hiding (isPointHidden), Size By (sizeScale), and
    // the timeline value (date), so this view responds to all three the
    // way the dot layer does.
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    const fdByObjectId = new Map<number, FormattedData>();
    for (const fd of formattedData) {
        if (fd.dataset_id === -1) continue;
        if (fd.x < minX) minX = fd.x;
        if (fd.x > maxX) maxX = fd.x;
        if (fd.y < minY) minY = fd.y;
        if (fd.y > maxY) maxY = fd.y;
        fdByObjectId.set(fd.id, fd);
    }
    if (!isFinite(minX) || !isFinite(minY)) return null;
    const width = maxX - minX || 1;
    const height = maxY - minY || 1;

    // Timeline window (throttled like the other CPU-side consumers —
    // contours/buckets — since chunks are filtered at layout time here).
    const timelineMin = throttledTimelineRange?.min ?? -Infinity;
    const timelineMax = throttledTimelineRange?.max ?? Infinity;

    // Majority legend color per trajectory (already majority-voted in
    // buildSisterData).
    const groupColor = new Map<string, Uint8Array>();
    for (const g of [...polygonDataArray, ...singleLinesArray, ...singlePointsArray]) {
        groupColor.set(g.id, g.color);
    }
    const defaultColor = Uint8Array.from([255, 200, 200]);

    const stepByObjectId = trajAlignment?.stepByObjectId;
    const deviationByObjectId = trajAlignment?.deviationByObjectId;
    const hasDeviation = !!(
        deviationByObjectId && deviationByObjectId.size > 0
    );

    const stepOf = (item: Data, idx: number, n: number) =>
        stepByObjectId?.get(item.object_id ?? item.id) ??
        (n > 1 ? idx / (n - 1) : 0.5);
    const devOf = (item: Data) =>
        deviationByObjectId?.get(item.object_id ?? item.id) ?? 0;

    // Per-step-bin robust stats (median + MAD) of deviation across ALL
    // chunks. Sparse bins fall back to the global stats.
    const BINS = 32;
    const median = (sorted: number[]) =>
        sorted.length === 0 ? 0 : sorted[Math.floor(sorted.length / 2)];
    const binOf = (t: number) =>
        Math.min(BINS - 1, Math.max(0, Math.floor(t * BINS)));
    let binStats: { med: number; mad: number }[] = [];
    if (hasDeviation) {
        const binValues: number[][] = Array.from({ length: BINS }, () => []);
        const allValues: number[] = [];
        sisterMembersByGroupId.forEach((members) => {
            const n = members.length;
            members.forEach((item, idx) => {
                const dev = devOf(item);
                binValues[binOf(stepOf(item, idx, n))].push(dev);
                allValues.push(dev);
            });
        });
        allValues.sort((a, b) => a - b);
        const globalMed = median(allValues);
        const globalMad = median(
            allValues.map((v) => Math.abs(v - globalMed)).sort((a, b) => a - b)
        );
        binStats = binValues.map((vals) => {
            if (vals.length < 10) return { med: globalMed, mad: globalMad };
            vals.sort((a, b) => a - b);
            const med = median(vals);
            let mad = median(
                vals.map((v) => Math.abs(v - med)).sort((a, b) => a - b)
            );
            if (mad < 1e-9) mad = globalMad;
            return { med, mad };
        });
    }

    // y mapping: baseline near the bottom; one robust z-unit = 8% of the
    // world height, clamped to [-1.5, +9] units so catastrophic outliers
    // stay on screen. Typical chunks (|z| ≲ 1) form a tight rail.
    const baseline = minY + height * 0.15;
    const zUnit = height * 0.08;
    const Z_MIN = -1.5;
    const Z_MAX = 9;
    // No-deviation fallback (backfill not run): nothing meaningful to put
    // on the y axis, so spread the flat trajectories evenly instead of
    // fusing them into one line.
    const flatRibbon = height * 0.7;

    const meanDeviationOf = (members: Data[]) => {
        if (!hasDeviation) return 0;
        let sum = 0;
        for (const item of members) sum += devOf(item);
        return sum / members.length;
    };

    // Low-deviation trajectories draw first so the deviant (interesting)
    // ones land on top of the pile.
    const groups = Array.from(sisterMembersByGroupId.entries());
    groups.sort(
        (a, b) =>
            meanDeviationOf(a[1]) - meanDeviationOf(b[1]) ||
            a[0].localeCompare(b[0])
    );

    const chunks: AlignedChunk[] = [];
    const trajectories: AlignedTrajectory[] = [];
    groups.forEach(([groupId, members], groupIdx) => {
        const flatOffset =
            !hasDeviation && groups.length > 1
                ? (groupIdx / (groups.length - 1)) * flatRibbon
                : 0;
        const n = members.length;
        const path: [number, number][] = [];
        let devSum = 0;
        let visibleCount = 0;
        members.forEach((item, idx) => {
            const oid = item.object_id ?? item.id;
            const fd = fdByObjectId.get(oid);
            // Respect the legend (category hide) and the timeline window,
            // exactly like the dot layer. Deviation stats above are
            // computed over ALL chunks so y positions stay stable while
            // filtering.
            if (!fd || isPointHidden(fd)) return;
            if (fd.date < timelineMin || fd.date > timelineMax) return;
            visibleCount += 1;
            const t = stepOf(item, idx, n);
            const dev = devOf(item);
            devSum += dev;
            const x = minX + t * width;
            let y = baseline + flatOffset;
            if (hasDeviation) {
                const { med, mad } = binStats[binOf(t)];
                const z = mad > 1e-9 ? (dev - med) / (1.4826 * mad) : 0;
                y = baseline + Math.max(Z_MIN, Math.min(Z_MAX, z)) * zUnit;
            }
            path.push([x, y]);
            chunks.push({
                id: oid,
                item,
                group: groupId,
                x,
                y,
                title: item.title,
                color:
                    sisterResolvedColorByObjectId.get(oid) ||
                    groupColor.get(groupId) ||
                    defaultColor,
                sizeScale: fd.sizeScale ?? 1,
            });
        });
        if (visibleCount >= 2) {
            trajectories.push({
                id: groupId,
                path,
                color: groupColor.get(groupId) || defaultColor,
                title: members[0].title,
                meanDeviation: devSum / visibleCount,
            });
        }
    });

    return {
        chunks,
        trajectories,
        // Geometry of the y mapping, for the axis-frame layers.
        frame: { minX, maxX, width, baseline, zUnit, hasDeviation },
    };
    // isPointHidden is a per-render closure; its inputs are listed instead.
    // eslint-disable-next-line react-hooks/exhaustive-deps
}, [
    displayMode,
    geometryMode,
    sisterMembersByGroupId,
    formattedData,
    polygonDataArray,
    singleLinesArray,
    singlePointsArray,
    sisterResolvedColorByObjectId,
    trajAlignment,
    throttledTimelineRange,
    selectedGroups,
    groupByDataset,
    metadataValueMap,
    useClusterTopic,
    useClustering,
    colorByField,
]);

const alignedSisterLinesLayer = useMemo(() => {
    if (!alignedLayout || alignedLayout.trajectories.length === 0) return null;
    return new PathLayer({
        id: 'sister-aligned-lines-layer',
        data: alignedLayout.trajectories,
        pickable: true,
        onHover: handleHover,
        onClick: (info) => {
            const traj = info?.object as AlignedTrajectory | undefined;
            if (traj) {
                setExpandedSisterId(String(traj.id));
                setPinnedSisterId(String(traj.id)); // click pins the expansion
            }
        },
        widthUnits: 'pixels',
        jointRounded: true,
        capRounded: true,
        getPath: (d: AlignedTrajectory) => d.path,
        // Translucent en masse so density reads; the PINNED (clicked)
        // trajectory draws opaque and thick on top, the hovered one gets a
        // lighter preview highlight.
        getColor: (d: AlignedTrajectory) =>
            d.id === pinnedSisterId
                ? [d.color[0], d.color[1], d.color[2], 255]
                : d.id === expandedSisterId
                ? [d.color[0], d.color[1], d.color[2], 200]
                : [d.color[0], d.color[1], d.color[2], 70],
        getWidth: (d: AlignedTrajectory) =>
            d.id === pinnedSisterId
                ? 3.5
                : d.id === expandedSisterId
                ? 2.5
                : 1.2,
        updateTriggers: {
            getColor: [expandedSisterId, pinnedSisterId],
            getWidth: [expandedSisterId, pinnedSisterId],
        },
    });
}, [alignedLayout, handleHover, expandedSisterId, pinnedSisterId]);

const alignedSisterPointsLayer = useMemo(() => {
    if (!alignedLayout || alignedLayout.chunks.length === 0) return null;
    return new ScatterplotLayer({
        id: 'sister-aligned-points-layer',
        data: alignedLayout.chunks,
        pickable: true,
        radiusUnits: 'pixels',
        // Chunks of the pinned (or, unpinned, the hovered) trajectory
        // enlarge for inspection; Size By scales radii like the dot layer.
        getRadius: (d: AlignedChunk) =>
            (d.group === effectiveExpandedSisterId ? 5 : 1.8) * d.sizeScale,
        stroked: true,
        lineWidthUnits: 'pixels',
        getLineWidth: (d: AlignedChunk) =>
            d.group === effectiveExpandedSisterId ? 1.5 : 0,
        getLineColor: [255, 255, 0, 255],
        getPosition: (d: AlignedChunk) => [d.x, d.y],
        getFillColor: (d: AlignedChunk) =>
            d.group === effectiveExpandedSisterId
                ? [d.color[0], d.color[1], d.color[2], 255]
                : [d.color[0], d.color[1], d.color[2], 140],
        onHover: handleChunkHover,
        onClick: (info) => {
            const d = info?.object as AlignedChunk | undefined;
            // Fly to the chunk's ALIGNED position, not its UMAP slot.
            if (d?.item) inspectSisterChunk(d.item, [d.x, d.y]);
        },
        updateTriggers: {
            getRadius: [effectiveExpandedSisterId],
            getLineWidth: [effectiveExpandedSisterId],
            getFillColor: [effectiveExpandedSisterId],
        },
    });
}, [alignedLayout, effectiveExpandedSisterId, handleChunkHover, inspectSisterChunk]);

// Axis frame for the aligned layout: baseline + z gridlines, x ticks over
// trajectory progress, and titles derived from the dataset (the backfill
// records which reference population the deviation is measured against in
// dataset.settings.trajectory_alignment). Non-pickable, drawn under the
// trajectories. Labels are ASCII-only (TextLayer's default characterSet).
const alignedAxesLayers = useMemo(() => {
    if (!alignedLayout) return null;
    const { minX, maxX, width, baseline, zUnit, hasDeviation } =
        alignedLayout.frame;
    const strong: [number, number, number, number] =
        theme === 'dark' ? [255, 255, 255, 150] : [0, 0, 0, 150];
    const faint: [number, number, number, number] =
        theme === 'dark' ? [255, 255, 255, 45] : [0, 0, 0, 45];
    const textColor: [number, number, number, number] =
        theme === 'dark' ? [255, 255, 255, 210] : [0, 0, 0, 210];

    interface AxisLine {
        path: [number, number][];
        color: [number, number, number, number];
    }
    interface AxisLabel {
        position: [number, number];
        text: string;
        size: number;
        anchor: 'start' | 'middle' | 'end';
        angle?: number;
    }
    const gridlines: AxisLine[] = [];
    const labels: AxisLabel[] = [];

    // Horizontal gridlines at z = 0 (baseline, emphasized), +3, +6, +9.
    const zTicks = hasDeviation ? [0, 3, 6, 9] : [0];
    for (const z of zTicks) {
        const y = baseline + z * zUnit;
        gridlines.push({
            path: [
                [minX, y],
                [maxX, y],
            ],
            color: z === 0 ? strong : faint,
        });
        labels.push({
            position: [minX - width * 0.008, y],
            text: z === 0 ? (hasDeviation ? 'typical' : 'trajectories') : `+${z}z`,
            size: 11,
            anchor: 'end',
        });
    }

    // x ticks over trajectory progress.
    const xTicks: [number, string][] = [
        [0, 'start'],
        [0.25, '25%'],
        [0.5, '50%'],
        [0.75, '75%'],
        [1, 'end'],
    ];
    for (const [t, label] of xTicks) {
        const x = minX + t * width;
        gridlines.push({
            path: [
                [x, baseline],
                [x, baseline - 0.3 * zUnit],
            ],
            color: strong,
        });
        labels.push({
            position: [x, baseline - 0.9 * zUnit],
            text: label,
            size: 11,
            anchor: 'middle',
        });
    }
    labels.push({
        position: [minX + width / 2, baseline - 1.8 * zUnit],
        text: 'position within trajectory',
        size: 12,
        anchor: 'middle',
    });

    // y title: name the reference population the backfill recorded.
    const ta = dataset?.settings?.trajectory_alignment;
    const yTitle = !hasDeviation
        ? 'no alignment data - run: make backfill-trajectory-alignment'
        : ta?.unsupervised || ta?.success_value === 'all'
        ? 'deviation from typical trajectory behavior at this stage (robust z)'
        : `deviation from typical "${ta?.success_value ?? 'success'}" behavior at this stage (robust z)`;
    labels.push({
        position: [minX - width * 0.03, baseline + (hasDeviation ? 4.5 : 0) * zUnit],
        text: yTitle,
        size: 12,
        anchor: 'middle',
        angle: 90,
    });

    return [
        new PathLayer({
            id: 'sister-aligned-axis-lines-layer',
            data: gridlines,
            pickable: false,
            widthUnits: 'pixels',
            getWidth: 1,
            getPath: (d: AxisLine) => d.path,
            getColor: (d: AxisLine) => d.color,
        }),
        new TextLayer({
            id: 'sister-aligned-axis-labels-layer',
            data: labels,
            pickable: false,
            getPosition: (d: AxisLabel) => d.position,
            getText: (d: AxisLabel) => d.text,
            getSize: (d: AxisLabel) => d.size,
            getAngle: (d: AxisLabel) => d.angle ?? 0,
            getTextAnchor: (d: AxisLabel) => d.anchor,
            getAlignmentBaseline: 'center',
            getColor: textColor,
        }),
    ];
}, [alignedLayout, theme, dataset?.settings]);
// ---------------------------------------------------------------------------



    // Use an array to track clicked item IDs
    const [clickedItemIds, setClickedItemIds] = useState<number[]>([]);

    // Per-atlas data slices, hoisted out of the thumbnailLayer memo: that
    // memo re-runs on every zoom tick (viewState.zoom dep), and re-filtering
    // all points × atlases per tick was a major wheel-zoom cost at 800k.
    // These slices only change when the data or atlas mappings change.
    const dataPerAtlas = useMemo(() => {
        if (!iconMappingsPerAtlas) return null;
        return iconMappingsPerAtlas.map((mapping) =>
            formattedData.filter((d) => mapping[`${d.id}.png`] !== undefined)
        );
    }, [formattedData, iconMappingsPerAtlas]);

    // ---- One stacking order for tiles, titles and placeholders -------------
    // Each point's rank in the data order is its depth in the detail layers
    // (utils/stackOrder.ts), so a tile and its title stack as one unit against
    // the neighbours they overlap. The model matrix cancels the view's 2^zoom
    // on z so the depth holds at every zoom.
    const stackRanks = useStackRanks(formattedData);
    const stackStep = stackZStep(effectivePointCount);
    const stackMatrix = useMemo(() => stackModelMatrix(viewState.zoom), [viewState.zoom]);

    // ---- Viewport culling for the per-point detail layers ------------------
    // Titles, thumbnails and placeholders only show once the camera is deep
    // enough that a handful of points fill the screen, yet they used to carry
    // every point (5M+ glyph instances at 120k titles) — laid out at load, on
    // every colour / highlight change and, through an identity-compared
    // trigger, on every zoom tick, while invisible. They now get exactly the
    // points that can be on screen (utils/viewportCull.ts), or a stable empty
    // array while hidden. Show Thumbnails renders every tile as a tile map, so
    // that mode keeps the full list. Nothing visible changes.
    const previewIsSnapTitles = snapToGrid && forceThumbnailsVisible && !!snapResult;
    const previewIsVirtualTitles =
        !previewIsSnapTitles && forceThumbnailsVisible && virtualCellSize != null;
    const previewTitleCellSize = previewIsSnapTitles
        ? snapResult!.cellSize
        : previewIsVirtualTitles
          ? virtualCellSize
          : null;
    // Show Thumbnails: world-sized titles appear once the on-screen cell is
    // large enough to hold text. Same rule the previews layer's `visible`
    // prop had.
    const forcePreviewsVisible =
        forceThumbnailsVisible &&
        (previewTitleCellSize !== null
            ? previewTitleCellSize * Math.pow(2, viewState.zoom) > 200
            : viewState.zoom >= thumbnailCutOff);
    // Progressive disclosure: the per-point layers are culled to the viewport
    // from the density gate's floor (utils/thumbnailGate.ts), which is also
    // where the on-screen count that decides "few enough points for tiles?"
    // comes from. Below it nothing per-point can show, so the O(n) pass is
    // skipped.
    const gateMinZoom = densityGateMinZoom(previewCutOff);
    const progressiveCullActive =
        !forceThumbnailsVisible && viewState.zoom >= gateMinZoom;
    const detailCullActive = forceThumbnailsVisible
        ? forcePreviewsVisible
        : viewState.zoom >= previewCutOff || progressiveCullActive;
    const viewTargetX = viewState.target?.[0];
    const viewTargetY = viewState.target?.[1];
    const pointsInViewRef = useRef<FormattedData[]>(EMPTY_POINTS);
    const pointsInView = useMemo(() => {
        if (!detailCullActive) return EMPTY_POINTS;
        const w =
            windowSize.width ||
            (typeof window !== 'undefined' ? window.innerWidth : 0);
        const h =
            windowSize.height ||
            (typeof window !== 'undefined' ? window.innerHeight : 0);
        if (!w || !h) return formattedData; // unknown viewport: no culling
        const bounds = orthographicViewBounds(
            [viewTargetX ?? 0, viewTargetY ?? 0],
            viewState.zoom,
            w,
            h,
            DETAIL_CULL_MARGIN
        );
        const next = selectPointsInBounds(
            formattedData,
            snapResult?.dataPositions,
            bounds,
            pointsInViewRef.current
        );
        pointsInViewRef.current = next;
        return next;
    }, [
        detailCullActive,
        formattedData,
        snapResult,
        viewTargetX,
        viewTargetY,
        viewState.zoom,
        windowSize.width,
        windowSize.height,
    ]);
    // Points strictly inside the viewport (no pan margin): what the density
    // gate counts. A second, cheap pass over the already-culled set.
    const onScreenCount = useMemo(() => {
        if (!progressiveCullActive || pointsInView.length === 0) return 0;
        const w =
            windowSize.width ||
            (typeof window !== 'undefined' ? window.innerWidth : 0);
        const h =
            windowSize.height ||
            (typeof window !== 'undefined' ? window.innerHeight : 0);
        if (!w || !h) return pointsInView.length;
        return countInBounds(
            pointsInView,
            snapResult?.dataPositions,
            orthographicViewBounds(
                [viewTargetX ?? 0, viewTargetY ?? 0],
                viewState.zoom,
                w,
                h,
                0
            )
        );
    }, [
        progressiveCullActive,
        pointsInView,
        snapResult,
        viewTargetX,
        viewTargetY,
        viewState.zoom,
        windowSize.width,
        windowSize.height,
    ]);
    // Thumbnails without Show Thumbnails: past the dataset-size cutoff as
    // before, OR earlier whenever few enough points are on screen (with
    // hysteresis, so a pan along the boundary does not flicker). The cutoffs
    // alone sit where fewer than one point is on screen for datasets above
    // ~10k points — see utils/thumbnailGate.ts.
    const thumbsShownRef = useRef(false);
    const progressiveThumbnailsVisible =
        !forceThumbnailsVisible &&
        progressiveThumbnailsShowing({
            zoom: viewState.zoom,
            thumbnailCutOff,
            gateMinZoom,
            onScreen: onScreenCount,
            wasShowing: thumbsShownRef.current,
        });
    thumbsShownRef.current = progressiveThumbnailsVisible;
    // The one definition every layer reads (dot, thumbnail, placeholder,
    // hovered tile, titles): forced on, or revealed by zoom / density.
    const thumbnailsShowing = forceThumbnailsVisible || progressiveThumbnailsVisible;
    const previewsVisible = forceThumbnailsVisible
        ? forcePreviewsVisible
        : thumbnailsShowing || viewState.zoom >= previewCutOff;
    // Mail landscapes: a card per message in view, drawn on demand. null
    // everywhere else, and until the first cards are painted.
    const mailCardAtlas = useMailCards({
        enabled: mailCards && progressiveThumbnailsVisible,
        datasetId: dataset?.id,
        baseUrl: BASE_URL,
        points: pointsInView,
        centreX: viewTargetX ?? 0,
        centreY: viewTargetY ?? 0,
        colorOf: resolveColor,
    });
    // While cards are drawn there are no title pills: a card carries its
    // subject, and a pill for a message past the card limit would sit on
    // top of its neighbours' cards (that message keeps its dot).
    const previewPoints = previewsVisible && !mailCardAtlas ? pointsInView : EMPTY_POINTS;
    // Primitive getText trigger: deck.gl forwards it NESTED inside the
    // background sub-layer's getBoundingRect trigger, where an array is
    // compared by identity — a fresh array on every render re-laid-out every
    // title on every zoom tick. The truncation length also depends on
    // thumbnailsShowing, so it is part of the signature.
    const previewTextSignature = `${semanticAxesActive}|${xAxis}|${thumbnailsShowing}`;
    const thumbnailPointsPerAtlas = useMemo(() => {
        if (!dataPerAtlas) return null;
        if (forceThumbnailsVisible) return dataPerAtlas;
        if (!progressiveThumbnailsVisible || !iconMappingsPerAtlas) {
            return dataPerAtlas.map(() => EMPTY_POINTS);
        }
        return iconMappingsPerAtlas.map((mapping) =>
            pointsInView.filter((d) => mapping[`${d.id}.png`] !== undefined)
        );
    }, [
        dataPerAtlas,
        forceThumbnailsVisible,
        progressiveThumbnailsVisible,
        iconMappingsPerAtlas,
        pointsInView,
    ]);
    // Points with no tile in any atlas (the placeholder layer's data in Show
    // Thumbnails mode). Independent of zoom — this used to be re-filtered on
    // every zoom tick.
    const missingThumbnailPoints = useMemo(() => {
        if (!atlases.length || !iconMappingsPerAtlas) return EMPTY_POINTS;
        return formattedData.filter((d) => {
            const key = `${d.id}.png`;
            return !iconMappingsPerAtlas.some((m) => m[key] !== undefined);
        });
    }, [atlases.length, iconMappingsPerAtlas, formattedData]);

    const thumbnailLayer = useMemo(() => {
        const hasTiles = !!iconMappingsPerAtlas && !!atlases && atlases.length > 0;
        if (!hasTiles && !mailCardAtlas) {
            return null; // Skip rendering the layer
        }

        const defaultKey = 'default';

        // Shared callback factories (same logic for every atlas layer)
        const getPosition = (d: FormattedData) => {
            const z = stackZ(stackRanks.get(d.id), stackStep, clickedItemIds.lastIndexOf(d.id));
            if (snapResult) {
                const pos = snapResult.dataPositions.get(d.id);
                if (pos) return [pos[0], pos[1], z];
            }
            return [d.x, d.y, z];
        };

        // The hovered tile is drawn again on top by hoveredThumbnailLayer
        // (same size, position, white border), so the hover state is no
        // longer part of these accessors — it used to recolour every tile in
        // every atlas on each hover change.
        // Keyword + QA + manual-list highlight: the dot layer is hidden
        // once thumbnails appear, so previously a keyword search produced
        // no visible change at any zoom level where you'd actually look
        // at content. Mirror the previewsLayer (titles) logic — items in
        // the match set keep their colour, everything else dims — so
        // keyword search affects thumbnails the same way it affects dots
        // and titles.
        const getColor = (data: FormattedData) => {
            const [cr, cg, cb] = resolveColor(data);
            if (isDimmedByLegendSearch(data)) {
                const invisible =
                    isPointHidden(data) ||
                    (isTopicSelected && !selectedObjectIds.has(data.id));
                return invisible ? [0, 0, 0, 0] : [169, 169, 169, 100];
            }
            if (
                qaHighlightSet !== null ||
                keywordMatchSet !== null ||
                objectsInList.size !== 0
            ) {
                const inQAResults =
                    qaHighlightSet !== null && qaHighlightSet.has(data.id);
                const inKeywordMatches =
                    keywordMatchSet !== null && keywordMatchSet.has(data.id);
                const inObjectsInList = objectsInListIds.has(data.id);
                if (inQAResults || inKeywordMatches || inObjectsInList) {
                    return [cr, cg, cb, 255];
                }
                return [169, 169, 169, 100];
            }
            if (isTopicSelected) {
                const newOpacity =
                    selectedObjectIds.has(data.id) && !isPointHidden(data)
                        ? 255
                        : 0;
                return [cr, cg, cb, newOpacity];
            } else {
                return isPointHidden(data) ? [0, 0, 0, 0] : [cr, cg, cb, 255];
            }
        };

        const getBorderColor = (data: FormattedData) => {
            const [cr, cg, cb] = resolveColor(data);
            if (isDimmedByLegendSearch(data)) {
                const invisible =
                    isPointHidden(data) ||
                    (isTopicSelected && !selectedObjectIds.has(data.id));
                return invisible ? [0, 0, 0, 0] : [169, 169, 169, 100];
            }
            if (
                qaHighlightSet !== null ||
                keywordMatchSet !== null ||
                objectsInList.size !== 0
            ) {
                const inQAResults =
                    qaHighlightSet !== null && qaHighlightSet.has(data.id);
                const inKeywordMatches =
                    keywordMatchSet !== null && keywordMatchSet.has(data.id);
                const inObjectsInList = objectsInListIds.has(data.id);
                if (inQAResults || inKeywordMatches || inObjectsInList) {
                    return [cr, cg, cb, 255];
                }
                return [169, 169, 169, 100];
            }
            if (isTopicSelected) {
                const newOpacity =
                    selectedObjectIds.has(data.id) && !isPointHidden(data)
                        ? 255
                        : 0;
                return [cr, cg, cb, newOpacity];
            }
            return isPointHidden(data)
                ? [0, 0, 0, 0]
                : [cr, cg, cb, 255];
        };

        // Create one RoundedIconLayer per atlas texture. Filter each
        // layer's data to only the points whose thumbnail tile lives in
        // THIS atlas — previously every layer carried all formattedData
        // and fell back to a transparent default for tiles in other
        // atlases. That created two cumulative bugs:
        //   1. ~5x per-frame work (5 atlases x 7k points all going
        //      through the IconLayer pipeline every frame). Visible as
        //      lag while snap-to-grid + thumbnails were both on.
        //   2. Each layer drew RoundedIconLayer's border around every
        //      datapoint — including those rendering the transparent
        //      default — so every dot accumulated 5 stacked borders.
        //      The "nested square inside the thumbnail" the user saw
        //      was 4 borders from the OTHER atlases bleeding through
        //      around the one real thumbnail.
        // Items without a thumbnail in ANY atlas no longer render an
        // icon at all — they just show as scatterplot dots, same as
        // they do below the thumbnail-visibility zoom cutoff.

        // Snap-to-grid + thumbnails: size icons in WORLD units to fit the
        // (fixed, zoom-independent) grid cell. Letting the icon grow with
        // zoom — rather than capping at a fixed pixel size — keeps the
        // thumbnail filling its cell as the user zooms in. The previous
        // 150 px cap froze the icon at low zoom while the cell continued
        // to grow on screen, so the thumbnail visually "shrank" inside
        // its cell and the title (which grows with zoom) eventually
        // dwarfed it. Source tiles are 256 px native; deck.gl bilinearly
        // upsamples past that, which is fine at the zoom range bounded
        // by computedMaxZoom. Outside snap mode we keep the original
        // pixel-sized growth (thumbnails at UMAP positions, allowed to
        // overlap — the user is fine with that).
        // World-sized thumbnail mode: icons are sized in world units so
        // they shrink to a low-res tile-map view at zoom-out and grow
        // naturally as the user zooms in. Two sources of cell size:
        //   - snapResult.cellSize (real grid spacing) when snap is on
        //   - virtualCellSize (avg inter-point distance from data
        //     extent / count) when snap is off but Show Thumbnails is on
        // The non-force case (progressive disclosure) keeps the legacy
        // pixel-sized growth above thumbnailCutOff.
        const isSnapThumbs = snapToGrid && forceThumbnailsVisible && snapResult;
        const isVirtualThumbs = !isSnapThumbs && forceThumbnailsVisible && virtualCellSize != null;
        const effectiveCellSize = isSnapThumbs
            ? snapResult.cellSize
            : (isVirtualThumbs ? virtualCellSize : null);
        const worldSizedThumbs = effectiveCellSize !== null;
        const thumbSizeProps: any = worldSizedThumbs
            ? {
                  sizeUnits: 'common',
                  // thumbnailFill (user slider, default 0.82) controls the
                  // gap between neighbouring thumbnails: 1.0 = neighbours
                  // touch, lower = more empty space (only strictly enforced
                  // in snap mode; in non-snap dense clusters can still
                  // overlap, by design).
                  getSize: effectiveCellSize * thumbnailFill,
                  sizeScale: 1,
                  sizeMinPixels: 0,
                  // Virtual-cell mode (force-on + snap-off): cap pixel
                  // size at the source tile's native resolution. Items
                  // are at fixed UMAP positions, so as zoom grows the
                  // SPACING between items grows linearly while the
                  // thumbnail plateaus at the cap — items visibly
                  // disperse and become individually legible. Without
                  // the cap, thumbnails grow in lock-step with spacing
                  // and the relative overlap is identical at every zoom.
                  // Snap mode intentionally has no cap: the grid IS the
                  // layout, and a cap would shrink thumbnails inside
                  // their cells (the user previously reported "image
                  // gets smaller" from exactly that pattern).
                  ...(isVirtualThumbs ? { sizeMaxPixels: 256 } : {}),
              }
            : {
                  // Progressive-disclosure mode: grows with zoom beyond
                  // thumbnailCutOff so thumbnails gradually separate then
                  // become readable at deep zoom.
                  sizeScale:
                      150 *
                      Math.pow(2, Math.max(0, viewState.zoom - thumbnailCutOff) * 0.6),
              };

        // One layer per atlas, mounted for as long as the atlas has a tile
        // for any point — with empty data and `visible: false` while
        // thumbnails are hidden — so deck.gl loads each atlas texture once,
        // at open, and keeps it. Dropping the layer while hidden (the old
        // `length === 0 → null`) released the texture on every zoom-out and
        // re-downloaded, decoded and uploaded every atlas on every zoom-in:
        // the seconds-long gap between the title band switching and the
        // tiles appearing. See utils/thumbnailLayers.ts.
        // Mail landscapes: one layer over the on-demand card texture, with
        // the tile layer's own position, stacking, dim / hide and timeline
        // rules. A card is wider than tall and the layer sizes an icon by
        // its longer side, so the scale is the card's on-screen width.
        if (mailCardAtlas) {
            const growth = Math.pow(2, Math.max(0, viewState.zoom - thumbnailCutOff) * 0.6);
            return [
                new RoundedIconLayer({
                    id: 'mail-card-layer',
                    data: mailCardAtlas.points,
                    pickable: true,
                    onHover: handleHover,
                    iconAtlas: mailCardAtlas.image as any,
                    iconMapping: mailCardAtlas.mapping,
                    getIcon: (d: any) => String(d.id),
                    getPosition: getPosition as any,
                    modelMatrix: stackMatrix as any,
                    sizeScale: MAIL_CARD_SCREEN_WIDTH * growth,
                    borderWidth: 0.008,
                    cornerRadius: 0.05,
                    visible: thumbnailsShowing,
                    getColor: getColor as any,
                    getBorderColor: getBorderColor as any,
                    extensions: [new DataFilterExtension({ filterSize: 1 })] as any,
                    getFilterValue: (d: FormattedData) => d.date,
                    filterRange: [
                        scatterFilterRange?.min ?? -Infinity,
                        scatterFilterRange?.max ?? Infinity,
                    ],
                    parameters: { depthTest: true },
                    onClick: (info: any) => {
                        handleThumbnailClick(info);
                    },
                    updateTriggers: {
                        getPosition: [clickedItemIds, snapResult, stackRanks, stackStep],
                        getIcon: mailCardAtlas,
                        getFilterValue: mailCardAtlas,
                        filterRange: scatterFilterRange,
                        getColor: [
                            selectedObjectIds,
                            selectedGroups,
                            isTopicSelected,
                            objectsInListIds,
                            qaSearchResults,
                            qaHighlightSig,
                            keywordMatchSet,
                            isDimmedByLegendSearch,
                        ],
                        getBorderColor: [
                            selectedObjectIds,
                            selectedGroups,
                            isTopicSelected,
                            objectsInListIds,
                            qaSearchResults,
                            qaHighlightSig,
                            keywordMatchSet,
                            isDimmedByLegendSearch,
                            activeHierarchyLevel,
                            clusteringViewMethod,
                            subClusterColorMap,
                        ],
                    },
                }),
            ];
        }
        if (!hasTiles) return null;

        const atlasPlans = planAtlasLayers(
            dataPerAtlas,
            thumbnailPointsPerAtlas,
            thumbnailsShowing
        );

        return atlases.map((atlas, i) => {
            const mapping = iconMappingsPerAtlas[i];
            if (!mapping) return null;

            const plan = atlasPlans[i];
            if (!plan) return null;
            const dataForThisAtlas = plan.data;

            const atlasUrl = atlas.url?.startsWith('/')
                ? `${BASE_URL}${atlas.url}`
                : atlas.url;

            return new RoundedIconLayer({
                id: `thumbnail-layer-${i}`,
                data: dataForThisAtlas,
                pickable: true,
                onHover: handleHover,
                iconAtlas: atlasUrl,
                iconMapping: mapping,

                getPosition: getPosition as any,
                modelMatrix: stackMatrix,

                // Every datapoint in this layer's data has its tile in
                // this atlas — no fallback needed.
                getIcon: (d: any) => `${d.id}.png`,

                // Pixel-sized (overlap-allowed) or world-sized (snap, fits
                // the grid cell) depending on mode — see thumbSizeProps.
                ...thumbSizeProps,
                borderWidth: 0.04,
                cornerRadius: 0.08,

                visible: plan.visible,

                getColor: getColor as any,
                getBorderColor: getBorderColor as any,

                extensions: [new DataFilterExtension({ filterSize: 1 })] as any,
                getFilterValue: (d: FormattedData) => d.date,
                filterRange: [
                    scatterFilterRange?.min ?? -Infinity,
                    scatterFilterRange?.max ?? Infinity,
                ],

                parameters: {
                    depthTest: true,
                },

                onClick: (info: any, event: any) => {
                    handleThumbnailClick(info);
                },

                updateTriggers: {
                    getPosition: [clickedItemIds, snapResult, stackRanks, stackStep],
                    getFilterValue: dataForThisAtlas.length,
                    filterRange: scatterFilterRange,
                    getColor: [
                        selectedObjectIds,
                        selectedGroups,
                        isTopicSelected,
                        objectsInListIds,
                        qaSearchResults,
                        qaHighlightSig,
                        keywordMatchSet,
                        isDimmedByLegendSearch,
                        activeHierarchyLevel,
                        clusteringViewMethod,
                        subClusterColorMap,
                    ],
                    getBorderColor: [
                        selectedObjectIds,
                        selectedGroups,
                        isTopicSelected,
                        objectsInListIds,
                        qaSearchResults,
                        qaHighlightSig,
                        keywordMatchSet,
                        isDimmedByLegendSearch,
                        activeHierarchyLevel,
                        clusteringViewMethod,
                        subClusterColorMap,
                    ],
                },
            });
        }).filter(Boolean);
    }, [
        mailCardAtlas,
        scatterFilterRange,
        dataPerAtlas,
        thumbnailPointsPerAtlas,
        stackRanks,
        stackStep,
        stackMatrix,
        qaHighlightSet,
        atlasMetadata,
        viewState.zoom,
        atlasHeights,
        atlasWidths,
        atlases,
        iconMappingsPerAtlas,
        isMetaKeyPressed,
        isCtrlKeyPressed,
        forceThumbnailsVisible,
        thumbnailsShowing,
        clickedItemIds,
        onDataClick,
        selectedObjectIds,
        selectedGroups,
        isTopicSelected,
        data,
        objectsInList,
        objectsInListIds,
        qaSearchResults,
        keywordMatchSet,
        isDimmedByLegendSearch,
        cursorSelected,
        addSelected,
        snapResult,
        snapToGrid,
        virtualCellSize,
        thumbnailCutOff,
        thumbnailFill,
        activeHierarchyLevel,
        clusteringViewMethod,
        subClusterAssignments,
        subClusterColorMap,
    ]);

    // Placeholder layer for items that have NO entry in any atlas (failed
    // thumbnail render, missing sibling-alias, etc.). Without this, the
    // progressive-disclosure zoom would surface the title in "above the
    // thumbnail" position with empty space beneath — looks like a bug
    // (user can't tell whether the thumbnail is still loading or just
    // never existed). Renders a translucent grey rounded box at the
    // same size + position as the real thumbnail would have occupied.
    const placeholderLayer = useMemo(() => {
        if (!thumbnailsShowing) return null;
        if (!atlases.length || !iconMappingsPerAtlas) return null;

        const missing = forceThumbnailsVisible
            ? missingThumbnailPoints
            : pointsInView.filter((d) => {
                  const key = `${d.id}.png`;
                  return !iconMappingsPerAtlas.some((m) => m[key] !== undefined);
              });
        if (missing.length === 0) return null;

        const getPosition = (d: FormattedData) => {
            const z = stackZ(stackRanks.get(d.id), stackStep);
            if (snapResult) {
                const pos = snapResult.dataPositions.get(d.id);
                if (pos) return [pos[0], pos[1], z];
            }
            return [d.x, d.y, z];
        };

        // Same effective-cell-size logic as the real thumbnail layer
        // (snapResult.cellSize when snap is on, virtualCellSize when
        // force-on + snap-off, null when neither) so placeholders sit at
        // the same size + position as the missing tile would have.
        const isSnapPlaceholder = snapToGrid && forceThumbnailsVisible && snapResult;
        const isVirtualPlaceholder = !isSnapPlaceholder && forceThumbnailsVisible && virtualCellSize != null;
        const placeholderCellSize = isSnapPlaceholder
            ? snapResult.cellSize
            : (isVirtualPlaceholder ? virtualCellSize : null);
        const sizeProps: any = placeholderCellSize !== null
            ? {
                  sizeUnits: 'common',
                  getSize: placeholderCellSize * thumbnailFill,
                  sizeScale: 1,
                  sizeMinPixels: 0,
                  // Mirror the real thumbnail layer's pixel cap in
                  // virtual-cell mode (see thumbnailLayer comment).
                  ...(isVirtualPlaceholder ? { sizeMaxPixels: 256 } : {}),
              }
            : {
                  sizeScale:
                      150 *
                      Math.pow(2, Math.max(0, viewState.zoom - thumbnailCutOff) * 0.6),
              };

        return new RoundedIconLayer({
            id: 'thumbnail-placeholder',
            data: missing,
            pickable: true,
            onHover: handleHover,
            iconAtlas: PLACEHOLDER_ATLAS_URL,
            iconMapping: PLACEHOLDER_ICON_MAPPING,
            getIcon: () => 'placeholder',
            getPosition: getPosition as any,
            modelMatrix: stackMatrix,
            ...sizeProps,
            // Translucent dark-grey fill + brighter grey rounded border.
            // Same border/corner geometry as the real thumbnail layer so
            // placeholders sit cleanly in the grid alongside them.
            getColor: (() => [60, 60, 60, 140]) as any,
            getBorderColor: (() => [180, 180, 180, 220]) as any,
            borderWidth: 0.04,
            cornerRadius: 0.08,
            extensions: [new DataFilterExtension({ filterSize: 1 })] as any,
            getFilterValue: (d: FormattedData) => d.date,
            filterRange: [
                scatterFilterRange?.min ?? -Infinity,
                scatterFilterRange?.max ?? Infinity,
            ],
            parameters: { depthTest: true },
            updateTriggers: {
                getPosition: [snapResult, stackRanks, stackStep],
                getFilterValue: missing.length,
            },
        });
    }, [
        forceThumbnailsVisible,
        thumbnailsShowing,
        viewState.zoom,
        thumbnailCutOff,
        atlases.length,
        iconMappingsPerAtlas,
        missingThumbnailPoints,
        pointsInView,
        stackRanks,
        stackStep,
        stackMatrix,
        snapResult,
        snapToGrid,
        virtualCellSize,
        thumbnailFill,
        scatterFilterRange,
    ]);

    // "Pop to top" layer for the hovered thumbnail. The main thumbnailLayer
    // renders with `depthTest: true` and every tile at its stacking depth
    // (utils/stackOrder.ts), so in dense clusters the hovered tile stays
    // partially covered by the neighbours stacked above it. This layer
    // re-renders ONLY the hovered tile, after every other thumbnail/title
    // layer, with depthTest disabled so it unconditionally overdraws.
    // Re-uses thumbnailLayer's sizing/positioning math so the popped tile
    // is pixel-identical to the original (no jump on hover-on/off).
    const hoveredThumbnailLayer = useMemo(() => {
        const hoveredId = hoveredObject?.object?.id;
        if (hoveredId == null) return null;
        if (mailCardAtlas) {
            // The hovered card, redrawn over its neighbours.
            if (!mailCardAtlas.ids.has(hoveredId)) return null;
            const card = mailCardAtlas.points.find((d) => d.id === hoveredId);
            if (!card) return null;
            const growth = Math.pow(2, Math.max(0, viewState.zoom - thumbnailCutOff) * 0.6);
            return new RoundedIconLayer({
                id: 'hovered-mail-card',
                data: [card],
                pickable: false,
                iconAtlas: mailCardAtlas.image as any,
                iconMapping: mailCardAtlas.mapping,
                getIcon: (d: any) => String(d.id),
                getPosition: ((d: any) => [d.x, d.y, 0]) as any,
                sizeScale: MAIL_CARD_SCREEN_WIDTH * growth,
                borderWidth: 0.014,
                cornerRadius: 0.05,
                visible: thumbnailsShowing,
                getColor: (() => [255, 255, 255, 255]) as any,
                getBorderColor: ((d: any) => {
                    const [r, g, b] = resolveColor(d);
                    return [r, g, b, 255];
                }) as any,
                parameters: { depthTest: false },
                updateTriggers: { getIcon: mailCardAtlas },
            });
        }
        if (!atlases.length || !iconMappingsPerAtlas) return null;
        const hoveredItem = formattedData.find((d) => d.id === hoveredId);
        if (!hoveredItem) return null;
        // Locate which atlas holds this tile (placeholder items aren't in
        // any atlas — skip; the placeholderLayer handles their hover via
        // its own border/color path).
        let atlasIdx = -1;
        for (let i = 0; i < iconMappingsPerAtlas.length; i++) {
            if (iconMappingsPerAtlas[i][`${hoveredId}.png`] !== undefined) {
                atlasIdx = i;
                break;
            }
        }
        if (atlasIdx === -1) return null;
        const atlas = atlases[atlasIdx];
        const mapping = iconMappingsPerAtlas[atlasIdx];
        const atlasUrl = atlas.url?.startsWith('/')
            ? `${BASE_URL}${atlas.url}`
            : atlas.url;
        // Mirror thumbnailLayer sizing exactly.
        const isSnap = snapToGrid && forceThumbnailsVisible && snapResult;
        const isVirtual = !isSnap && forceThumbnailsVisible && virtualCellSize != null;
        const cell = isSnap
            ? snapResult.cellSize
            : (isVirtual ? virtualCellSize : null);
        const sizeProps: any = cell !== null
            ? {
                  sizeUnits: 'common',
                  getSize: cell * thumbnailFill,
                  sizeScale: 1,
                  sizeMinPixels: 0,
                  ...(isVirtual ? { sizeMaxPixels: 256 } : {}),
              }
            : {
                  sizeScale:
                      150 *
                      Math.pow(2, Math.max(0, viewState.zoom - thumbnailCutOff) * 0.6),
              };
        const getPosition = (d: any) => {
            if (snapResult) {
                const pos = snapResult.dataPositions.get(d.id);
                if (pos) return [pos[0], pos[1], 0];
            }
            return [d.x, d.y, 0];
        };
        return new RoundedIconLayer({
            id: 'hovered-thumbnail',
            data: [hoveredItem],
            pickable: false, // already picked via the main layer; avoid double-picking
            iconAtlas: atlasUrl,
            iconMapping: mapping,
            getIcon: (d: any) => `${d.id}.png`,
            getPosition: getPosition as any,
            ...sizeProps,
            borderWidth: 0.04,
            cornerRadius: 0.08,
            visible: thumbnailsShowing,
            // Show the tile's original colour (so the image isn't washed out)
            // with a white hover border to match the main layer's hover state.
            getColor: (d: any) => {
                const [r, g, b] = resolveColor(d);
                return [r, g, b, 255];
            },
            getBorderColor: (() => [255, 255, 255, 255]) as any,
            parameters: { depthTest: false },
        });
    }, [
        mailCardAtlas,
        resolveColor,
        hoveredObject?.object?.id,
        formattedData,
        atlases,
        iconMappingsPerAtlas,
        snapResult,
        snapToGrid,
        virtualCellSize,
        thumbnailFill,
        forceThumbnailsVisible,
        thumbnailsShowing,
        viewState.zoom,
        thumbnailCutOff,
    ]);

    const topicsGridLayers = useMemo(() => {
        return topicsGridData.map((topicGridData, index) => {
            const layerId = `grid-layer-${index}`;
            cursorLayerIds.current.add(layerId);
            return new ScatterplotLayer({
                ...defaultDataLayerProps,
                id: layerId,
                data: topicGridData,
                visible: true,
                getRadius: () => viewState.zoom * 1.25,
                radiusScale: 1,
                getPosition: (data: FormattedData) => [data.x, data.y],
            });
        });
    }, [defaultDataLayerProps, topicsGridData]);

    const topologicalDataLayer = useMemo(() => {
        // Hide dots when thumbnails are visible (forced or via progressive zoom disclosure).
        // Graceful fallback: if the atlas fetch failed (`atlases` is empty —
        // ERR_CONTENT_LENGTH_MISMATCH, dataset still processing, server
        // 500…), thumbnails can't render at all. In that case keep dots
        // visible at every zoom level so the map shows SOMETHING instead
        // of going blank when the user toggles Show Thumbnails on.
        const atlasesLoaded = atlases.length > 0;
        let visible: any;
        if (!atlasesLoaded) {
            visible = true;
        } else if (thumbnailsShowing) {
            visible = false;
        } else {
            visible = (defaultDataLayerProps as any).visible;
        }
        // PointsLayer resolves picking info from the typed-array container.
        return new PointsLayer({
            ...defaultDataLayerProps,
            visible,
        });
    }, [defaultDataLayerProps, thumbnailsShowing, atlases.length]);

    // World position where the search result should display, with snap-grid
    // remap applied. Single source of truth so the camera fly-to and the
    // search "spotlight" ScatterplotLayer can never drift out of alignment
    // (the previous bug: camera flew to the snapped item position but the
    // spotlight drew at the raw transformed UMAP position, so they sat in
    // different spots). Outside snap mode this collapses to exactly the
    // same coordinates the old code path used.
    const searchResultDisplayPos = useMemo<[number, number] | null>(() => {
        if (!searchResult) return null;
        const wx = transformX(+searchResult.x);
        const wy = transformY(+searchResult.y);
        if (snapResult && formattedData.length > 0) {
            let bestId: number | null = null;
            let bestDist = Infinity;
            for (const d of formattedData) {
                const dx = d.x - wx;
                const dy = d.y - wy;
                const dist = dx * dx + dy * dy;
                if (dist < bestDist) {
                    bestDist = dist;
                    bestId = d.id;
                }
            }
            const snapPos = bestId != null
                ? snapResult.dataPositions.get(bestId)
                : null;
            if (snapPos) return [snapPos[0], snapPos[1]];
        }
        return [wx, wy];
    }, [searchResult, snapResult, formattedData, transformX, transformY]);

    const searchLayer = useMemo(
        () =>
            new ScatterplotLayer({
                id: 'search-layer',
                data: searchResultDisplayPos ? [searchResultDisplayPos] : [],
                opacity: 0.3,
                filled: true,
                getRadius: (5000 / formattedData.length + 6) * 5,
                getPosition: (pos: [number, number]) => [pos[0], pos[1]],
                getFillColor: [255, 255, 255],
                visible: searchResultDisplayPos !== null,
            }),
        [formattedData.length, searchResultDisplayPos]
    );

    useEffect(() => {
        if (searchResult !== undefined && searchResultDisplayPos) {
            const [tx, ty] = searchResultDisplayPos;
            setViewState({
                ...viewState,
                target: [tx, ty, 0],
                zoom: searchZoomToLevel,
                transitionDuration: 1000,
                transitionInterpolator: new LinearInterpolator({
                    transitionProps: ['target', 'zoom'],
                }),
                transitionEasing: (t: number) =>
                    -(Math.cos(Math.PI * t) - 1) / 2,
            } as ViewState);
        }
    }, [searchResult]);

    const previewsLayer = useMemo(
        () => {
            // Zoom scale factor: titles grow in sync with thumbnails past thumbnailCutOff
            const extraZoom = Math.max(0, viewState.zoom - thumbnailCutOff);
            const zoomGrowth = thumbnailsShowing ? Math.pow(2, extraZoom * 0.6) : 1;
            // When the thumbnail layer is sizing icons in WORLD units
            // (snap-on OR force-on+snap-off with virtualCellSize), titles
            // must follow the same scaling to stay visually proportional.
            // The legacy `12 * zoomGrowth` formula grew exponentially with
            // zoom while the thumbnail held at a fixed-pixel cap, eventually
            // dwarfing the image. Common-units title sizing keeps the
            // title/thumbnail ratio locked at every zoom level.
            const isSnapTitles = snapToGrid && forceThumbnailsVisible && snapResult;
            const isVirtualTitles = !isSnapTitles && forceThumbnailsVisible && virtualCellSize != null;
            const titleCellSize = isSnapTitles
                ? snapResult.cellSize
                : (isVirtualTitles ? virtualCellSize : null);
            const worldSizedTitles = titleCellSize !== null;
            const titleSizeProps: any = worldSizedTitles
                ? {
                      sizeUnits: 'common',
                      getSize: titleCellSize * 0.06,
                      sizeMinPixels: 8,
                      // Virtual-cell mode (force-on + snap-off) caps the
                      // thumbnail at 256 px; use a proportional title
                      // cap (~19% of thumb) so once both have plateaued
                      // the title stays a label, not the dominant
                      // element. Without this, the title's 96 px cap
                      // fires later than the thumbnail's 256 px cap, so
                      // between those two zooms the title keeps growing
                      // against a frozen thumb and the ratio drifts to
                      // ~37% — the user reported that as "titles much
                      // larger than thumbnails". Snap mode keeps the 96
                      // px cap because thumbs there are uncapped (the
                      // ratio stays small at every zoom).
                      sizeMaxPixels: isVirtualTitles ? 48 : 96,
                  }
                : {
                      // Title-only band (past previewCutOff, before
                      // thumbnails): ramp size from 11px up to 16px across the
                      // band so titles start small where they're densest and
                      // reach full size just before thumbnails take over.
                      getSize: thumbnailsShowing
                          ? 12 * zoomGrowth
                          : 11 +
                            5 *
                                Math.min(
                                    1,
                                    Math.max(
                                        0,
                                        (viewState.zoom - previewCutOff) /
                                            Math.max(thumbnailCutOff - previewCutOff, 0.001)
                                    )
                                ),
                  };
            // Declutter the title-only band: collision-cull overlapping title
            // cards so only as many titles render as actually fit, more
            // appearing as zoom opens up space. Positions never move (unlike
            // snap-to-grid, which is a layout mode and is untouched — this
            // band is gated to plain progressive disclosure only: no
            // world-sized titles, no thumbnails, no semantic time axis).
            // Culled titles still show their dot underneath.
            const plainTitleBand =
                !worldSizedTitles &&
                !thumbnailsShowing &&
                !(semanticAxesActive && xAxis === 'time');
            return new TextLayer({
                id: 'previews-layer',
                data: previewPoints,
                pickable: true,
                onHover: handleHover,
                // The title shares its point's depth with the tile (and
                // placeholder) under it — utils/stackOrder.ts — so a title
                // never pokes through a tile that covers its own.
                getPosition: (data: FormattedData) => {
                    const z = stackZ(stackRanks.get(data.id), stackStep);
                    if (snapResult) {
                        const pos = snapResult.dataPositions.get(data.id);
                        if (pos) return [pos[0], pos[1], z];
                    }
                    return [data.x, data.y, z];
                },
                modelMatrix: stackMatrix,
                getText: (data: FormattedData) => {
                    if (semanticAxesActive && xAxis === 'time') {
                        // Real Object.date, not the timeline slider value
                        // (a custom field's number would read as 1970).
                        const ts = getTimeAxisTimestamp(data);
                        return Number.isFinite(ts)
                            ? new Date(ts).getFullYear().toString()
                            : '';
                    }
                    if (thumbnailsShowing) {
                        const maxChars = 20;
                        return data.title.length > maxChars
                            ? data.title.slice(0, maxChars - 3) + '...'
                            : data.title;
                    }
                    return data.title.length > 16
                        ? data.title.slice(0, 16) + '...'
                        : data.title;
                },
                ...titleSizeProps,
                getTextAnchor: 'middle',
                // The platform's three accessors, wrapped below: filescape
                // redraws the pill (utils/filescapeTitles) from their answers.
                ...titlePillColors({
                text: (data: FormattedData) => {
                    // Dim titles of docs outside the active search / keyword /
                    // list set, mirroring the dot and thumbnail layers so the
                    // highlight is consistent across all three zoom levels.
                    if (isDimmedByLegendSearch(data)) {
                        const invisible =
                            isPointHidden(data) ||
                            (isTopicSelected && !selectedObjectIds.has(data.id));
                        return invisible ? [0, 0, 0, 0] : [213, 213, 213, 213];
                    }
                    if (
                        qaHighlightSet !== null ||
                        keywordMatchSet !== null ||
                        objectsInList.size !== 0
                    ) {
                        const inResults =
                            (qaHighlightSet !== null && qaHighlightSet.has(data.id)) ||
                            (keywordMatchSet !== null && keywordMatchSet.has(data.id)) ||
                            objectsInListIds.has(data.id);
                        return inResults ? [255, 255, 255, 255] : [213, 213, 213, 213];
                    }
                    if (isTopicSelected) {
                        const newOpacity =
                            selectedObjectIds.has(data.id) && !isPointHidden(data)
                                ? 255
                                : 0;
                        return [newOpacity, newOpacity, newOpacity, newOpacity];
                    }
                    return isPointHidden(data) ? [0, 0, 0, 0] : [255, 255, 255, 255];
                },
                fill: (data: FormattedData) => {
                    const [cr, cg, cb] = resolveColor(data);
                    if (isDimmedByLegendSearch(data)) {
                        const invisible =
                            isPointHidden(data) ||
                            (isTopicSelected && !selectedObjectIds.has(data.id));
                        return invisible ? [0, 0, 0, 0] : [213, 213, 213, 213];
                    }
                    if (
                        qaHighlightSet !== null ||
                        keywordMatchSet !== null ||
                        objectsInList.size !== 0
                    ) {
                        const inResults =
                            (qaHighlightSet !== null && qaHighlightSet.has(data.id)) ||
                            (keywordMatchSet !== null && keywordMatchSet.has(data.id)) ||
                            objectsInListIds.has(data.id);
                        return inResults ? [cr, cg, cb, 255] : [213, 213, 213, 213];
                    }
                    if (isTopicSelected) {
                        const newOpacity =
                            selectedObjectIds.has(data.id) && !isPointHidden(data)
                                ? 255
                                : 0;
                        return [cr, cg, cb, newOpacity];
                    }
                    return isPointHidden(data) ? [0, 0, 0, 0] : [cr, cg, cb, 255];
                },
                border: (data: FormattedData) => {
                    if (isDimmedByLegendSearch(data)) {
                        const invisible =
                            isPointHidden(data) ||
                            (isTopicSelected && !selectedObjectIds.has(data.id));
                        return invisible ? [0, 0, 0, 0] : [213, 213, 213, 213];
                    }
                    if (
                        qaHighlightSet !== null ||
                        keywordMatchSet !== null ||
                        objectsInList.size !== 0
                    ) {
                        const inResults =
                            (qaHighlightSet !== null && qaHighlightSet.has(data.id)) ||
                            (keywordMatchSet !== null && keywordMatchSet.has(data.id)) ||
                            objectsInListIds.has(data.id);
                        return inResults ? [255, 255, 255, 255] : [213, 213, 213, 213];
                    }
                    if (isTopicSelected) {
                        const newOpacity =
                            selectedObjectIds.has(data.id) && !isPointHidden(data)
                                ? 255
                                : 0;
                        return [newOpacity, newOpacity, newOpacity, newOpacity];
                    }
                    return isPointHidden(data) ? [0, 0, 0, 0] : [255, 255, 255, 255];
                },
                }),
                background: true,
                getBorderWidth: (data: FormattedData) =>
                    data.id === sidebarObject?.id ? 4 : IS_FILESCAPE ? 1 : 0,
                onClick: (info, _) => {
                    if (
                        !isPointHidden(info.object) &&
                        (!isTopicSelected ||
                            selectedObjectIds.has(info.object.id))
                    ) {
                        const flyTo = snapResult?.dataPositions.get(info.object.id);
                        onDataClick(
                            info.object,
                            viewStateRef.current,
                            setViewState,
                            zoomToLevel,
                            setSidebarObject,
                            cursorSelected,
                            addSelected,
                            addObjectToList,
                            handleRemoveFromList,
                            undefined,
                            flyTo
                        );
                    }
                },
                backgroundPadding: worldSizedTitles
                    ? [4, 1]
                    : (thumbnailsShowing ? [4 * zoomGrowth, 1 * zoomGrowth] : [8, 8]),
                backgroundBorderRadius: 6,
                maxWidth: thumbnailsShowing ? 100 : 10.0,
                fontFamily: IS_FILESCAPE ? 'system-ui, -apple-system, Helvetica, Arial' : 'Arial',
                // Title progressive disclosure. When thumbnails are
                // force-visible (Show Thumbnails on) at low zoom they're
                // densely packed/overlapping, and one title per item
                // completely buries the thumbnails. So with force on, only
                // reveal titles once zoomed in to thumbnailCutOff — the same
                // zoom at which thumbnails naturally appear/separate — so
                // titles show up only when there's room for them. Without
                // force on, behavior is unchanged (titles from previewCutOff;
                // they also serve as the dot labels below thumbnailCutOff).
                // In world-sized mode visibility is decoupled from
                // thumbnailCutOff (the dynamic maxZoom can sit below it for
                // small datasets): titles show once the on-screen cell is
                // large enough to hold text. See previewsVisible above.
                visible: previewsVisible,
                getPixelOffset: thumbnailsShowing
                    ? (data: FormattedData) => {
                        // Compute per-item offset based on icon aspect ratio so
                        // the title sits just above the visible image rect, not
                        // above the icon's full square bounding box (which
                        // leaves a big gap for landscape thumbnails). Search
                        // all atlas mappings — using iconMapping (= atlas_0
                        // only) misses tiles in atlases 1..N and silently
                        // falls back to the default. That was the cause of
                        // the "title floats high above short rectangles" bug.
                        //
                        // The rendered pixel size depends on the sizing mode:
                        //   - snap+force: icon is cellSize*thumbnailFill in
                        //     WORLD units, so its pixel height is
                        //     cellSize*fill*min(aspect,1) * 2^zoom.
                        //   - everywhere else: 150 * min(aspect,1) * zoomGrowth
                        //     (the legacy pixel-sized formula).
                        const worldToPixels = Math.pow(2, viewState.zoom);
                        // In virtual-cell mode the thumbnail is capped at 256
                        // px (see thumbnailLayer); mirror that cap here so the
                        // title doesn't drift higher than the actual rendered
                        // icon top once zoom pushes past the cap point.
                        const iconBasePx = worldSizedTitles
                            ? (isVirtualTitles
                                ? Math.min(titleCellSize * thumbnailFill * worldToPixels, 256)
                                : titleCellSize * thumbnailFill * worldToPixels)
                            : 150 * zoomGrowth;
                        if (iconMappingsPerAtlas) {
                            const key = `${data.id}.png`;
                            for (const mapping of iconMappingsPerAtlas) {
                                const meta = mapping[key];
                                if (meta && meta.original_width && meta.original_height) {
                                    const aspect = meta.original_height / meta.original_width;
                                    const renderedHeight = iconBasePx * Math.min(aspect, 1);
                                    return [0, -(renderedHeight / 2 + 2)];
                                }
                            }
                        }
                        return [0, -(iconBasePx / 2 + 2)];
                    }
                    : [0, 0],
                getAlignmentBaseline: thumbnailsShowing ? 'bottom' : 'center',
                // Collision culling for the title-only band (see
                // plainTitleBand above). Priorities keep the sidebar item and
                // QA-highlighted docs visible over background titles; other
                // titles get a stable per-id priority so the culled subset is
                // deterministic (no flicker between frames at a given zoom).
                collisionEnabled: plainTitleBand,
                collisionGroup: 'preview-titles',
                getCollisionPriority: (data: FormattedData) => {
                    if (sidebarObject?.id === data.id) return 950;
                    if (qaHighlightSet !== null && qaHighlightSet.has(data.id)) return 900;
                    return ((data.id * 37) % 1600) - 800;
                },
                collisionTestProps: PREVIEW_COLLISION_TEST_PROPS,
                extensions: [
                    new DataFilterExtension({ filterSize: 1 }),
                    new CollisionFilterExtension(),
                ] as any,
                getFilterValue: (data: FormattedData) => data.date,
                filterRange: [
                    scatterFilterRange?.min ?? -Infinity,
                    scatterFilterRange?.max ?? Infinity,
                ],
                updateTriggers: {
                    visible: [viewState.zoom, snapToGrid, forceThumbnailsVisible, thumbnailsShowing],
                    getBorderWidth: sidebarObject?.id,
                    getText: previewTextSignature,
                    getFilterValue: previewPoints.length,
                    getCollisionPriority: [qaHighlightSig, sidebarObject?.id],
                    getColor: [
                        selectedGroups,
                        selectedObjectIds,
                        objectsInListIds,
                        qaSearchResults,
                        keywordMatchSet,
                        isDimmedByLegendSearch,
                        highlightSignature,
                        qaHighlightSig,
                    ],
                    getBackgroundColor: [
                        selectedGroups,
                        selectedObjectIds,
                        objectsInListIds,
                        activeHierarchyLevel,
                        clusteringViewMethod,
                        subClusterColorMap,
                        qaSearchResults,
                        keywordMatchSet,
                        isDimmedByLegendSearch,
                        highlightSignature,
                        qaHighlightSig,
                    ],
                    getBorderColor: [
                        selectedGroups,
                        selectedObjectIds,
                        objectsInListIds,
                        qaSearchResults,
                        keywordMatchSet,
                        isDimmedByLegendSearch,
                        highlightSignature,
                        qaHighlightSig,
                    ],
                    getPixelOffset: [forceThumbnailsVisible, thumbnailsShowing, iconMappingsPerAtlas, viewState.zoom, thumbnailCutOff, thumbnailFill],
                    getPosition: [snapResult, stackRanks, stackStep],
                },
            });
        },
        [
            previewPoints,
            stackRanks,
            stackStep,
            stackMatrix,
            previewsVisible,
            thumbnailsShowing,
            previewTextSignature,
            qaHighlightSet,
            semanticAxesActive,
            xAxis,
            sidebarObject?.id,
            // zoom primitive, not the viewState object — the object changes
            // identity every pan frame and rebuilt this 800k TextLayer per
            // frame. Only zoom is read; onClick uses viewStateRef.
            viewState.zoom,
            scatterFilterRange,
            selectedGroups,
            selectedObjectIds,
            objectsInList,
            objectsInListIds,
            cursorSelected,
            addSelected,
            addObjectToList,
            handleRemoveFromList,
            iconMapping,
            forceThumbnailsVisible,
            previewCutOff,
            thumbnailCutOff,
            snapResult,
            snapToGrid,
            virtualCellSize,
            thumbnailFill,
            activeHierarchyLevel,
            clusteringViewMethod,
            subClusterAssignments,
            subClusterColorMap,
            qaSearchResults,
            keywordMatchSet,
            isDimmedByLegendSearch,
            highlightSignature,
            isTopicSelected,
        ]
    );

    // "Pop to top" layer for the hovered item's title. Clones previewsLayer
    // (so every accessor — size, colour, padding, pixel-offset above the
    // thumb — is pixel-identical to the baseline render) but with data
    // narrowed to the hovered item and depth-test disabled, then inserted
    // after previewsLayer in the layer list so it unconditionally
    // overdraws neighbouring titles. Only rendered when previewsLayer is
    // already visible — hovering doesn't force a title to appear that the
    // current zoom/mode wouldn't show anyway.
    const hoveredTitleLayer = useMemo(() => {
        const hoveredId = hoveredObject?.object?.id;
        if (hoveredId == null || !previewsLayer) return null;
        if (!previewsLayer.props.visible) return null;
        const hoveredItem = formattedData.find((d) => d.id === hoveredId);
        if (!hoveredItem) return null;
        return previewsLayer.clone({
            id: 'hovered-title',
            data: [hoveredItem],
            pickable: false,
            // The hovered title must always draw — exempt it from the
            // title-band collision culling (it would otherwise compete in the
            // shared 'preview-titles' collision group and could lose).
            // `collisionEnabled` is injected by CollisionFilterExtension and
            // is absent from clone()'s static TextLayerProps type, hence the
            // cast (the constructor call tolerates it; clone() does not).
            collisionEnabled: false,
            parameters: {
                ...(previewsLayer.props as any).parameters,
                depthTest: false,
            },
        } as any);
    }, [previewsLayer, hoveredObject?.object?.id, formattedData]);

    const contourLineColor: [number, number, number] = theme === 'dark' ? [255, 255, 255] : [0, 0, 0];
    const canvasTextColor: [number, number, number, number] = theme === 'dark' ? [255, 255, 255, 255] : [0, 0, 0, 255];
    // Only the hovered TOPIC's text matters to the label layers below; keying
    // on the whole hover info rebuilt them on every pointer move.
    const hoveredTopicText: string | undefined = hoveredObject?.object?.text;

    // Algorithmic Mirror (ADR-074): cluster phrases are Geist at the text
    // weight (545) with a black stroke (mirror-design/). deck.gl
    // rasterises its glyph atlas on a 2D canvas, so the label layers start on
    // Helvetica and switch once the brand face has loaded (the fontFamily
    // change rebuilds the atlas exactly once). Every other brand keeps
    // Helvetica and the theme-inverse stroke it had.
    const isMirrorBrand = ACTIVE_BRAND.slug === 'mirror';
    const mirrorLabelFontReady = useFontReady(isMirrorBrand ? "545 14px 'Geist'" : null);
    const labelFontFamily = isMirrorBrand && mirrorLabelFontReady ? "'Geist', Helvetica, sans-serif" : 'Helvetica';
    const labelFontWeight: number | string = isMirrorBrand && mirrorLabelFontReady ? 545 : 'normal';
    const labelOutlineColor = useMemo<[number, number, number, number]>(
        () => (isMirrorBrand ? [0, 0, 0, 255] : theme === 'dark' ? [0, 0, 0, 255] : [255, 255, 255, 255]),
        [isMirrorBrand, theme]
    );

    const topicLayer = useMemo(() => {
        if (semanticAxesActive) {
            // Compute actual bounding box of the rendered data
            const xs = formattedData.map(d => d.x);
            const ys = formattedData.map(d => d.y);
            const [minX, maxX] = arrayExtent(xs);
            const [minY, maxY] = arrayExtent(ys);

            // Center of data
            const centerX = (minX + maxX) / 2;
            const centerY = (minY + maxY) / 2;

            // Extend axes beyond the data bounds
            const margin = 80;
            const left = minX - margin;
            const right = maxX + margin;
            const top = minY - margin;     // deck.gl: lower Y = up
            const bottom = maxY + margin;

            // Arrowhead size
            const ah = 15;

            // Semi-transparent color for axis lines
            const axisColor: [number, number, number, number] = theme === 'dark'
                ? [255, 255, 255, 80]
                : [0, 0, 0, 80];

            // In time mode, Y-axis sits at the left edge; otherwise at center
            const isTime = xAxis === 'time';
            const yAxisX = isTime ? left : centerX;

            const axisPaths = [
                {
                    id: 'x-axis-line',
                    path: [
                        [left, centerY],
                        [right, centerY],
                    ],
                    color: axisColor,
                },
                {
                    id: 'x-axis-arrow-head',
                    path: [
                        [right - ah, centerY - ah / 2],
                        [right, centerY],
                        [right - ah, centerY + ah / 2],
                    ],
                    color: axisColor,
                },
                // Negative X arrowhead only when not in time mode
                ...(!isTime ? [{
                    id: 'x-axis-arrow-head-neg',
                    path: [
                        [left + ah, centerY - ah / 2],
                        [left, centerY],
                        [left + ah, centerY + ah / 2],
                    ],
                    color: axisColor,
                }] : []),
                {
                    id: 'y-axis-line',
                    path: [
                        [yAxisX, bottom],
                        [yAxisX, top],
                    ],
                    color: axisColor,
                },
                {
                    id: 'y-axis-arrow-head',
                    path: [
                        [yAxisX - ah / 2, top + ah],
                        [yAxisX, top],
                        [yAxisX + ah / 2, top + ah],
                    ],
                    color: axisColor,
                },
                {
                    id: 'y-axis-arrow-head-neg',
                    path: [
                        [yAxisX - ah / 2, bottom - ah],
                        [yAxisX, bottom],
                        [yAxisX + ah / 2, bottom - ah],
                    ],
                    color: axisColor,
                },
            ];

            const xLabel = isTime ? 'Time' : xAxis;
            const axisLabels = [
                {
                    id: 'x-axis-label',
                    text: xLabel,
                    position: [right + 30, centerY],
                },
                // Negative X label only when not in time mode
                ...(!isTime ? [{
                    id: 'x-axis-label-neg',
                    text: `non-${xLabel}`,
                    position: [left - 30, centerY],
                }] : []),
                {
                    id: 'y-axis-label',
                    text: yAxis,
                    position: [yAxisX, top - 40],
                },
                {
                    id: 'y-axis-label-neg',
                    text: `non-${yAxis}`,
                    position: [yAxisX, bottom + 40],
                },
            ];

            const pathLayer = new PathLayer({
                id: 'axis-lines-layer',
                parameters: { depthTest: false },
                data: axisPaths,
                getPath: (d) => d.path,
                getColor: (d) => d.color,
                getWidth: 2,
                widthMinPixels: 1,
            });

            const textLayer = new TextLayer({
                id: 'axis-labels-layer',
                parameters: { depthTest: false },
                data: axisLabels,
                pickable: false,
                getPosition: (d) => d.position,
                getText: (d) => d.text,
                getSize: 28,
                getColor: canvasTextColor,
                getAngle: 0,
                getTextAnchor: (d) => {
                    if (d.id === 'x-axis-label-neg') return 'end';
                    if (d.id.startsWith('y-axis')) return 'middle';
                    return 'start';
                },
                getAlignmentBaseline: 'center',
                fontFamily: 'Arial',
                fontWeight: 600,
            });

            return [pathLayer, textLayer];
        } else if (IS_MIRROR) {
            // Mirror draws its cluster names as DOM pills (MirrorMapLabels).
            return null;
        } else if (clusteringViewMethod === 'hdbscan' && labellingMethod === 'top_down' && snappedHierarchyLabels.size > 0) {
            // Render one TextLayer per hierarchy level, each visible at its zoom threshold
            const [r, g, b] = canvasTextColor;
            // Outline color: inverse of text for readability over thumbnails
            // (Mirror: the deep indigo — see labelOutlineColor).
            const outlineColor: [number, number, number, number] = labelOutlineColor;

            return Array.from(snappedHierarchyLabels.entries()).map(([level, levelTopics]) => {
                const threshold = hierarchyZoomThresholds[level] ?? -Infinity;
                const alpha = Math.max(120, 255 - level * 40);

                // Lineage filter: when a topic is selected, drop labels that
                // aren't on its lineage so only ancestor / descendant topics
                // (parents and sub-topics) remain. null = show everything.
                const visibleLevelTopics = lineageLabelIds
                    ? levelTopics.filter((t) => lineageLabelIds.has(t.topic_id))
                    : levelTopics;

                return new TextLayer({
                    id: `hierarchy-labels-level-${level}`,
                    parameters: { depthTest: false },
                    data: visibleLevelTopics,
                    pickable: enableTopicSelection,
                    onHover: enableTopicSelection ? handleHover : undefined,
                    visible: viewState.zoom >= threshold,
                    getPosition: (topic: FormattedTopic) => [topic.x, topic.y],
                    // Mirror (ADR-074): cluster phrases are lowercase generated
                    // labels per the handoff; other brands keep the model's casing.
                    getText: (topic: FormattedTopic) =>
                        ACTIVE_BRAND.slug === 'mirror' ? topic.text.toLowerCase() : topic.text,
                    getSize: (topic: FormattedTopic) => topic.fontSize,
                    getAngle: 0,
                    getTextAnchor: 'middle',
                    getAlignmentBaseline: 'center',
                    getColor: (topic: FormattedTopic) => {
                        if (selectedTopics.length > 0) {
                            return selectedTopics.includes(topic.text)
                                ? [r, g, b, 255]
                                : [r, g, b, 80];
                        }
                        return [r, g, b, alpha];
                    },
                    outlineWidth: 3,
                    outlineColor,
                    fontSettings: {
                        sdf: true,
                    },
                    fontFamily: labelFontFamily,
                    fontWeight: labelFontWeight,
                    getCollisionPriority: (topic: FormattedTopic) => topic.ix,
                    collisionEnabled: true,
                    collisionGroup: `hierarchy-level-${level}`,
                    collisionTestProps: LABEL_COLLISION_TEST_PROPS,
                    onClick: (info: any) => {
                        if (!enableTopicSelection || !info.object) return;
                        const label = clusterLabels.find((l) => l.id === info.object.topic_id);
                        if (!label?.member_object_ids) return;
                        const memberIds = new Set(label.member_object_ids);
                        const alreadySelected = label.member_object_ids.every((id) => selectedObjectIds.has(id));
                        // map.topic_clicked telemetry (HDBSCAN hierarchy label).
                        emitTelemetryEvent({
                            name: 'map.topic_clicked',
                            payload: {
                                topic_id: String(info.object.topic_id),
                                action: alreadySelected ? 'clear' : 'highlight',
                                topic_name: info.object.text,
                            },
                        });
                        if (alreadySelected) {
                            const newSet = new Set(selectedObjectIds);
                            memberIds.forEach((id) => newSet.delete(id));
                            setSelectedObjectIds(newSet);
                            setSelectedTopics((prev) => prev.filter((t) => t !== info.object.text));
                        } else {
                            const newSet = new Set(selectedObjectIds);
                            memberIds.forEach((id) => newSet.add(id));
                            setSelectedObjectIds(newSet);
                            setSelectedTopics((prev) => [...prev, info.object.text]);
                        }
                    },
                    updateTriggers: {
                        getColor: [selectedTopics, theme],
                    },
                    extensions: [
                        new CollisionFilterExtension(),
                    ],
                });
            });
        } else {
            // Outline color: inverse of text for readability over thumbnails
            // (Mirror: the deep indigo — labelOutlineColor, memoised above).
            return new TextLayer({
                id: 'topics-layer',
                parameters: { depthTest: false },
                data: snappedTopics,
                pickable: enableTopicSelection,
                onHover: handleHover,
                visible: true, // viewState.zoom <= previewCutOff,
                getPosition: (topic: FormattedTopic) => [topic.x, topic.y],
                // Mirror (ADR-074): cluster phrases are lowercase generated
                // labels per the handoff; other brands keep the model's casing.
                getText: (topic: FormattedTopic) =>
                    isMirrorBrand ? topic.text.toLowerCase() : topic.text,
                getSize: (topic: FormattedTopic) => topic.fontSize,
                getAngle: 0,
                getTextAnchor: 'middle',
                getAlignmentBaseline: 'center',
                outlineWidth: 3,
                outlineColor: labelOutlineColor,
                getColor: (topic: FormattedTopic) => {
                    const isTopicSelected = selectedTopics.length > 0;
                    const isCurrentTopicSelected = selectedTopics.includes(
                        topic.text
                    );
                    const [r, g, b] = canvasTextColor;

                    if (
                        hoveredObject &&
                        hoveredObject.object &&
                        hoveredObject.object.text === topic.text
                    ) {
                        return [r, g, b, 200]; // Highlight color for hovered topic
                    }

                    if (isTopicSelected) {
                        if (isCurrentTopicSelected) {
                            return [r, g, b, 255]; // Full opacity for selected topics
                        } else {
                            return [r, g, b, 100]; // Reduced opacity for unselected topics
                        }
                    }

                    return [r, g, b, 255]; // Full opacity if no topics are selected
                },

                updateTriggers: {
                    getColor: [hoveredTopicText, isTopicSelected, selectedTopics, theme],
                    getFilterValue: scatterFilterRange,
                },
                fontSettings: {
                    sdf: true,
                },
                fontFamily: labelFontFamily,
                fontWeight: labelFontWeight,
                getCollisionPriority: (topic: FormattedTopic) => topic.ix,
                collisionEnabled: true,
                collisionTestProps: LABEL_COLLISION_TEST_PROPS,
                extensions: [
                    new CollisionFilterExtension(),
                    new DataFilterExtension({ filterSize: 2 }) as any,
                ],
                getFilterValue: (topic: FormattedTopic) => {
                    // Topics without dates (start=0, end=0) should always
                    // be visible — place them at the filter bounds so they
                    // pass through the DataFilterExtension range check.
                    const lo = scatterFilterRange?.min || 0;
                    const hi = scatterFilterRange?.max || 0;
                    return [
                        topic.start || lo,
                        topic.end || hi,
                    ];
                },
                // Overlap semantics: a label stays visible while its
                // [start, end] span intersects the timeline window —
                // start before the window's end AND end after the window's
                // start. The previous containment check (both endpoints
                // inside the window) hid every wide-span label the moment
                // the window shrank: top-down cluster labels span nearly
                // the whole dataset history, so scrubbing the timeline made
                // them all vanish while their clusters were still showing.
                filterRange: [
                    [
                        -Infinity,
                        scatterFilterRange?.max ?? Infinity,
                    ],
                    [
                        scatterFilterRange?.min ?? -Infinity,
                        Infinity,
                    ],
                ],
                onClick: (info, _) => {
                    if (enableTopicSelection) {
                        changeSelectedTopics(info.object.text);
                    }
                },
            });
        }
    }, [
        snappedTopics,
        snappedHierarchyLabels,
        clusteringViewMethod,
        labellingMethod,
        hierarchyZoomThresholds,
        viewState.zoom,
        scatterFilterRange,
        semanticAxesActive,
        xAxis,
        yAxis,
        windowSize.height,
        formattedData,
        hoveredTopicText,
        selectedTopics,
        selectedObjectIds,
        enableTopicSelection,
        clusterLabels,
        lineageLabelIds,
        theme,
        isMirrorBrand,
        labelFontFamily,
        labelFontWeight,
        labelOutlineColor,
    ]);

    // Filescape (ADR-074) draws the density contours as the handoff's
    // "terrain": fine ink hairlines whose opacity climbs with the iso level
    // (0.14 + i·0.02) and whose width steps from 0.8 to 0.95 px after the
    // outer three. The density of lines IS the elevation cue, so there is no
    // zoom fade. d3.contourDensity emits features in ascending threshold
    // order, so the feature index is the level.
    // Algorithmic Mirror draws the same iso-lines in its own ink: the
    // handoff's 0.7px strokes (0.8 is the thinnest a WebGL line reliably
    // draws) at opacity 0.14 + i·0.022, one width throughout.
    const terrainInk: [number, number, number] | null =
        ACTIVE_BRAND.slug === 'filescape' ? [15, 39, 64] : isMirrorBrand ? [242, 242, 242] : null;
    const terrainOpacityStep = isMirrorBrand ? 0.022 : 0.02;
    const terrainContours = terrainInk !== null;
    const contourLayer = useMemo(() => {
        if (IS_MIRROR) {
            // The mock's terrain: dotted white iso-lines (rgba(255,255,255,.3)
            // at .9, dash 1.2 / 4.2 px, 1.2 px wide), fainter behind a focus.
            return new GeoJsonLayer({
                id: 'contour-layer',
                data: contourData as Feature<Geometry, GeoJsonProperties>[],
                pickable: false,
                stroked: true,
                filled: false,
                lineWidthUnits: 'pixels',
                getLineWidth: 1.2,
                lineCapRounded: true,
                getLineColor: [255, 255, 255, mirrorFocusIds ? 35 : 69],
                getDashArray: [1, 3.5],
                dashJustified: false,
                extensions: [new PathStyleExtension({ dash: true })],
                visible: !snapToGrid && !(semanticAxesActive && xAxis === 'time'),
                updateTriggers: { getLineColor: !!mirrorFocusIds },
            } as any);
        }
        return new GeoJsonLayer({
            id: 'contour-layer',
            data: contourData as Feature<Geometry, GeoJsonProperties>[],
            pickable: false,
            stroked: true,
            filled: false,
            lineWidthScale: 1,
            lineWidthUnits: terrainContours ? 'pixels' : 'meters',
            lineWidthMinPixels: terrainContours ? 0.8 : 1,
            getLineColor: terrainInk
                ? (_f: Feature<Geometry, GeoJsonProperties>, { index }: { index: number }) =>
                      [
                          terrainInk[0],
                          terrainInk[1],
                          terrainInk[2],
                          Math.round(255 * Math.min(1, 0.14 + index * terrainOpacityStep)),
                      ]
                : contourLineColor,
            getLineWidth: terrainContours
                ? (_f: Feature<Geometry, GeoJsonProperties>, { index }: { index: number }) =>
                      isMirrorBrand ? 0.8 : index < 3 ? 0.8 : 0.95
                : 1,
            opacity: terrainContours ? 1 : 0.5 - Math.min(0.5, viewState.zoom / 4),
            visible: !snapToGrid && !(semanticAxesActive && xAxis === 'time'), // hide when snap-to-grid or trendline is shown
            updateTriggers: {
                opacity: viewState.zoom,
                visible: [semanticAxesActive, xAxis, snapToGrid],
                getLineColor: [theme, terrainContours],
                getLineWidth: terrainContours,
            },
        });
    }, [contourData, viewState.zoom, semanticAxesActive, xAxis, contourLineColor, theme, snapToGrid, terrainContours, mirrorFocusIds]);

    // ---- Algorithmic Mirror HUD bridge (ADR-074) ---------------------------
    // The HUD (brand/mirror/MapHud) reads the clusters off the same formatted
    // points the dots draw, counted over what is visible (platform on,
    // inside the time range), and drives the camera through the store.
    const mirrorOverview = useMemo(() => {
        if (!IS_MIRROR) return null;
        const pts = throttledFormattedData;
        const lo = scatterFilterRange?.min ?? -Infinity;
        const hi = scatterFilterRange?.max ?? Infinity;
        return summarize(
            pts,
            (i) => pts[i].date >= lo && pts[i].date <= hi,
            (i) => isPointHidden(pts[i])
        );
    }, [throttledFormattedData, scatterFilterRange, isPointHidden]);
    useEffect(() => {
        if (IS_MIRROR) useMirrorMapStore.getState().publish(throttledFormattedData, mirrorOverview);
    }, [throttledFormattedData, mirrorOverview]);
    useEffect(() => {
        if (IS_MIRROR) useMirrorMapStore.getState().setZoomFactor(Math.pow(2, viewState.zoom));
    }, [viewState.zoom]);
    const mirrorCamera = useMirrorMapStore((s) => s.camera);
    const mirrorOverviewRef = useRef(mirrorOverview);
    mirrorOverviewRef.current = mirrorOverview;
    useEffect(() => {
        const cmd = mirrorCamera.cmd;
        if (!IS_MIRROR || !cmd) return;
        const anim = {
            transitionDuration: 450,
            transitionInterpolator: new LinearInterpolator({ transitionProps: ['target', 'zoom'] }),
            transitionEasing: (t: number) => -(Math.cos(Math.PI * t) - 1) / 2,
        };
        const w = window.innerWidth;
        const h = window.innerHeight;
        setViewState((vs) => {
            const minZ = vs.minZoom ?? initialViewState.minZoom;
            const maxZ = Math.min(vs.maxZoom ?? initialViewState.maxZoom, computedMaxZoom);
            const clamp = (z: number) => Math.max(minZ, Math.min(maxZ, z));
            if (cmd.kind === 'in' || cmd.kind === 'out') {
                const z = clamp(vs.zoom + (cmd.kind === 'in' ? MIRROR_ZOOM_STEP : -MIRROR_ZOOM_STEP));
                return { ...vs, zoom: z, ...anim } as ViewState;
            }
            if (cmd.kind === 'fit') {
                return { ...vs, target: [centerX, centerY, 0], zoom: 0, ...anim } as ViewState;
            }
            const c = mirrorOverviewRef.current?.byKey.get(cmd.key);
            if (!c) return vs;
            const phone = w <= 700;
            const z = clamp(Math.max(vs.zoom, phone ? MIRROR_FOCUS_ZOOM_SMALL : MIRROR_FOCUS_ZOOM));
            // Centre the cluster in the part of the map the panel leaves
            // free: right of the panel on a desktop, above the sheet on a phone.
            const panel = document.querySelector('[data-mirror-panel]')?.getBoundingClientRect();
            const ox = !phone && panel && panel.width ? panel.right / 2 : 0;
            const oy = phone && panel && panel.height ? (h - panel.top) / 2 : 0;
            const scale = Math.pow(2, z);
            return {
                ...vs,
                target: [c.x - ox / scale, c.y + oy / scale, 0],
                zoom: z,
                ...anim,
            } as ViewState;
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [mirrorCamera.seq]);

    // Convergence Lens heatmap bitmap (single-hue + alpha ramp). Theme flows
    // through this memo the same way contourLayer wires theme into its
    // updateTriggers: a theme flip rebuilds the ImageData, which changes the
    // BitmapLayer's `image` prop and reloads the texture.
    const convergenceImage = useMemo(() => {
        if (!convergenceVisible || !convergence?.grid) return null;
        // ImageData is browser-only; skip during SSR.
        if (typeof ImageData === 'undefined') return null;
        const { width, height, values } = convergence.grid;
        if (!width || !height || values.length !== width * height) return null;
        // Warm amber reads on the dark theme; deeper orange on light.
        const [r, g, b] =
            theme === 'dark' ? [255, 176, 64] : [204, 85, 0];
        const rgba = new Uint8ClampedArray(width * height * 4);
        for (let row = 0; row < height; row++) {
            // Grid rows are y-ascending (row 0 = bounds ymin); ImageData row
            // 0 is the TOP of the bitmap (bounds ymax), so flip vertically.
            const srcRow = height - 1 - row;
            for (let col = 0; col < width; col++) {
                const v = values[srcRow * width + col];
                const idx = (row * width + col) * 4;
                rgba[idx] = r;
                rgba[idx + 1] = g;
                rgba[idx + 2] = b;
                // Alpha ramp with a small floor so the empty map stays clean.
                rgba[idx + 3] = v > 0.02 ? Math.round(255 * Math.pow(v, 0.75)) : 0;
            }
        }
        return new ImageData(rgba, width, height);
    }, [convergence, convergenceVisible, theme]);

    const convergenceLayer = useMemo(() => {
        if (!convergenceImage || !convergence) return null;
        if (snapToGrid || semanticAxesActive) return null; // raw-coord layout only
        const [xmin, ymin, xmax, ymax] = convergence.bounds;
        return new BitmapLayer({
            id: 'convergence-layer',
            image: convergenceImage,
            // Server bounds are raw reducer coords; transformX/transformY are
            // linear, so transforming the four corners places every grid cell
            // exactly where its points land on screen.
            bounds: [
                transformX(xmin),
                transformY(ymin),
                transformX(xmax),
                transformY(ymax),
            ],
            pickable: false,
            opacity: convergenceOpacity,
        });
    }, [
        convergenceImage,
        convergence,
        convergenceOpacity,
        transformX,
        transformY,
        snapToGrid,
        semanticAxesActive,
    ]);

// Layer to show sister points when a centroid is selected
const selectedSisterPointsLayer = useMemo(() => {
    // Only show if there are selected centroids in centroid mode
    if (
        displayMode !== DisplayModeOptions.SISTERS ||
        selectedObjectIds.size === 0 ||
        geometryMode !== 'centroid'
    ) {
        return null;
    }

    // Find all data points that belong to selected centroids
    const selectedSisterPoints = data.filter((item) =>
        item.sisters != null && selectedObjectIds.has(item.sisters)
    );

    if (selectedSisterPoints.length === 0) {
        return null;
    }

    // Chunks render with their legend color under the active color-by
    // setting (same resolution as the topological map dots).
    const defaultColor = Uint8Array.from([255, 200, 200]);
    const points = selectedSisterPoints.map((item) => ({
        id: item.object_id ?? item.id,
        item,
        x: transformX(item.x),
        y: transformY(item.y),
        color:
            sisterResolvedColorByObjectId.get(item.object_id ?? item.id) ||
            datasetColorMap.get(item.dataset_id) ||
            colorMap.get(item.group) ||
            defaultColor,
    }));

    return new ScatterplotLayer({
        id: 'selected-sister-points-layer',
        parameters: { depthTest: false },
        data: points,
        pickable: true,
        opacity: 0.8,
        radiusUnits: 'pixels',
        getRadius: 6,
        stroked: true,
        lineWidthUnits: 'pixels',
        getLineWidth: 2,
        getPosition: (d) => [d.x, d.y],
        getFillColor: (d) => [d.color[0], d.color[1], d.color[2], 255],
        getLineColor: [255, 255, 0, 255], // Yellow outline to match polygon hover
        onHover: handleChunkHover,
        onClick: (info) => {
            const chunk = (info?.object as { item?: Data })?.item;
            if (chunk) inspectSisterChunk(chunk);
        },
    });
}, [displayMode, selectedObjectIds, data, transformX, transformY, colorMap, datasetColorMap, sisterResolvedColorByObjectId, handleChunkHover, inspectSisterChunk, geometryMode]);


    const [isAddTopicInputVisible, setIsAddTopicInputVisible] =
        useState<boolean>(false);
    const [addTopicInputPosition, setAddTopicInputPosition] = useState<
        [number, number]
    >([0, 0]);
    const parentTopicRef = useRef<string>();
    const addTopicInputRef = useRef<HTMLInputElement>(null);

    const bucketLayerId = 'bucket-layer';
    const bucketLabelLayerId = 'buckets-labels-layer';
    const removeIconLayerId = 'remove-icon-layer';
    const addIconLayerId = 'add-icon-layer';

    // add layers that should have a cursor when you hover over them
    cursorLayerIds.current.add(removeIconLayerId);
    cursorLayerIds.current.add(addIconLayerId);
    // Sister-view layers are all clickable (expand a group / inspect a chunk)
    SISTER_GEOMETRY_LAYER_IDS.forEach((id) => cursorLayerIds.current.add(id));
    cursorLayerIds.current.add('expanded-sister-points-layer');
    cursorLayerIds.current.add('selected-sister-points-layer');
    cursorLayerIds.current.add('sister-aligned-points-layer');

    const bucketLayers = useMemo(() => {
        // sort the bucketData so that the hovered bucket appears in the front of the grid
        const sortedBucketData = [...bucketData].sort((a, b) => {
            const isAHovered =
                a.properties.index === hoveredObject?.object?.properties?.index;
            const isBHovered =
                b.properties.index === hoveredObject?.object?.properties?.index;
            return isAHovered ? 1 : isBHovered ? -1 : 0;
        });
        const opacity = 0.75;

        const getColor = (
            bucket: BucketsData | Feature<Geometry, BucketsLayerProperties>,
            layerId = null
        ): [number, number, number, number] => {
            const properties = bucket.properties;
            const hoveredColor: [number, number, number, number] = [
                230, 230, 230, 255,
            ]; // white
            let color: [number, number, number, number] = [
                properties.color[0],
                properties.color[1],
                properties.color[2],
                255,
            ];

            // hovered object is a bucket or a bucket's label
            if (
                hoveredObject?.object?.properties?.index === properties.index ||
                isInBoundingBox(hoveredObject?.object, properties.bucketBounds)
            ) {
                color = hoveredColor;
            }
            return color;
        };

        // bounding box for the buckets
        const bucketLayer = new GeoJsonLayer<BucketsLayerProperties>({
            id: bucketLayerId,
            data: sortedBucketData as Feature<Geometry, GeoJsonProperties>[],
            pickable: true,
            stroked: true,
            filled: false,
            getLineWidth: (bucket): number => {
                const properties = bucket.properties;
                const defaultLineWidth = 0.35;
                const hoveredLineWidth = 0.7;
                let lineWidth = defaultLineWidth;

                if (
                    hoveredObject?.object?.properties?.index ===
                    properties.index
                ) {
                    lineWidth = hoveredLineWidth;
                }
                return lineWidth;
            },
            lineWidthMinPixels: 1,
            onHover: handleHover,
            getLineColor: (bucket) => getColor(bucket, bucketLayerId),
            lineJointRounded: true,
            opacity: opacity,
            updateTriggers: {
                getLineColor: hoveredObject,
            },
        });

        // bucket labels
        const labelLayer = new TextLayer<BucketsData>({
            id: bucketLabelLayerId,
            data: sortedBucketData,
            pickable: true,
            sizeUnits: 'pixels',
            onHover: handleHover,
            getPosition: (bucket) => bucket.properties.labelPosition,
            getText: (bucket) => bucket.properties.label,
            getSize: () =>
                Math.log2(Math.sqrt(formattedData.length)) * viewState.zoom,
            getColor: getColor,
            getTextAnchor: (bucket): 'start' | 'middle' | 'end' => {
                let textAnchor: 'start' | 'middle' | 'end' = 'middle';
                const properties = bucket.properties;
                const bucketLabelSide: BucketLabelSides =
                    properties.bucketLabelSide;

                // aligning text at the start or end of the position depends on the side the label is on
                switch (bucketLabelSide) {
                    case BucketLabelSides.Left:
                        textAnchor = 'end';
                        break;
                    case BucketLabelSides.Right:
                        textAnchor = 'start';
                        break;
                }
                return textAnchor;
            },
            getAlignmentBaseline: 'center',
            fontFamily: 'Arial',
            updateTriggers: {
                getColor: hoveredObject,
                getSize: viewState.zoom,
            },
        });

        // add icon layer "+"
        const addIconSize = 0.075; // size of the "X" arms
        const addIconLines = [];
        bucketData.forEach((bucket) => {
            const { addIconPosition, label, index } = bucket.properties;
            if (addIconPosition) {
                const sharedProperties = {
                    label: label,
                    properties: { index: index },
                };
                addIconLines.push(
                    // vertical line of the plus sign
                    {
                        sourcePosition: [
                            addIconPosition[0],
                            addIconPosition[1] - addIconSize,
                        ],
                        targetPosition: [
                            addIconPosition[0],
                            addIconPosition[1] + addIconSize,
                        ],
                        ...sharedProperties,
                    }
                );
                addIconLines.push(
                    // horizontal line of the plus sign
                    {
                        sourcePosition: [
                            addIconPosition[0] - addIconSize,
                            addIconPosition[1],
                        ],
                        targetPosition: [
                            addIconPosition[0] + addIconSize,
                            addIconPosition[1],
                        ],
                        ...sharedProperties,
                    }
                );
            }
        });

        const addIconLayer = new LineLayer({
            id: addIconLayerId,
            data: addIconLines,
            pickable: true,
            onHover: handleHover,
            getSourcePosition: (d) => d.sourcePosition,
            getTargetPosition: (d) => d.targetPosition,
            getColor: [0, 255, 0],
            getWidth: () => 5 * viewState.zoom,
            widthUnits: 'pixels',
            onClick: ({ object }) => {
                parentTopicRef.current = object.label;
                setIsAddTopicInputVisible(true);
            },
            updateTriggers: {
                getWidth: viewState.zoom,
            },
        });

        const removeTopicFromAddedTopics = (topicToRemove: string) => {
            setAddedTopics((currAddedTopics) => {
                const updatedTopics: Record<string, any> = {};

                for (const [parent, children] of Object.entries(
                    currAddedTopics
                )) {
                    if (topicToRemove in children) {
                        const { [topicToRemove]: _, ...restChildren } =
                            children;

                        updatedTopics[parent] = restChildren;
                    } else {
                        updatedTopics[parent] = children;
                    }
                }

                return updatedTopics;
            });
        };

        // remove icon layer "X"
        const removeIconSize = 0.075; // size of the "X" arms
        const removeIconLines = [];
        bucketData.forEach((bucket) => {
            const { removeIconPosition, label, index } = bucket.properties;
            const sharedProperties = {
                label: label,
                properties: { index: index },
            };
            if (removeIconPosition) {
                removeIconLines.push(
                    // forward slash
                    {
                        sourcePosition: [
                            removeIconPosition[0] - removeIconSize,
                            removeIconPosition[1] - removeIconSize,
                        ],
                        targetPosition: [
                            removeIconPosition[0] + removeIconSize,
                            removeIconPosition[1] + removeIconSize,
                        ],
                        ...sharedProperties,
                    }
                );
                removeIconLines.push(
                    // backward slash
                    {
                        sourcePosition: [
                            removeIconPosition[0] - removeIconSize,
                            removeIconPosition[1] + removeIconSize,
                        ],
                        targetPosition: [
                            removeIconPosition[0] + removeIconSize,
                            removeIconPosition[1] - removeIconSize,
                        ],
                        ...sharedProperties,
                    }
                );
            }
        });

        const removeIconLayer = new LineLayer({
            id: removeIconLayerId,
            data: removeIconLines,
            pickable: true,
            onHover: handleHover,
            getSourcePosition: (d) => d.sourcePosition,
            getTargetPosition: (d) => d.targetPosition,
            getColor: [255, 0, 0],
            getWidth: () => 5 * viewState.zoom,
            widthUnits: 'pixels',
            onClick: ({ object }) => {
                const removedTopic = object.label;
                // remove topic from added topics
                removeTopicFromAddedTopics(removedTopic);
                // add removedTopics to removedTopics set
                setRemovedTopics((currRemovedTopics) => {
                    const updated = new Set(currRemovedTopics);
                    updated.add(removedTopic);
                    return updated;
                });
            },
            updateTriggers: {
                getWidth: viewState.zoom,
            },
        });

        return [bucketLayer, labelLayer, removeIconLayer, addIconLayer];
    }, [bucketData, viewState.zoom, hoveredObject]);

    const [displayErrorMessage, setDisplayErrorMessage] =
        useState<boolean>(false);
    const [errorMessage, setErrorMessage] = useState<string>();

    useEffect(() => {
        // autofocus on the add topic input when it become visible
        if (isAddTopicInputVisible && addTopicInputRef.current) {
            addTopicInputRef.current.focus();
        }
    }, [isAddTopicInputVisible, addTopicInputPosition]);

    const handleAddTopicSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        const newTopic = addTopicInputRef.current.value;
        if (allTopics.has(newTopic)) {
            setDisplayErrorMessage(true);
            setErrorMessage(
                `${newTopic} already exists. Please delete the topic before adding it again.`
            );
        } else if (newTopic !== '' && newTopic != null) {
            // remove new topic from removed topics if already there
            setRemovedTopics((currRemovedTopics) => {
                const updated = new Set(currRemovedTopics);
                updated.delete(newTopic); // or updated.delete(object.label) if dynamic
                return updated;
            });
            // add new topic to addedTopics
            setAddedTopics((currAddedTopics) => {
                const parentTopic = parentTopicRef.current;
                const newAddedTopics = { ...currAddedTopics };
                // if the parentTopic is an empty string then the newTopic is a parentTopic
                if (parentTopic == '') {
                    newAddedTopics[newTopic] = {};
                } else {
                    const existing = currAddedTopics[parentTopic] ?? {};
                    newAddedTopics[parentTopic] = {
                        ...existing,
                        [newTopic]: {},
                    };
                }
                return newAddedTopics;
            });
            addTopicInputRef.current.value = null;
        }
        setIsAddTopicInputVisible(false);
    };

    function generateSmoothLine(
        points: { x: number; y: number }[],
        resolution = 80
    ): [number, number][] {
        // Create virtual SVG path
        const lineGen = d3Line<{ x: number; y: number }>()
            .x((d) => d.x)
            .y((d) => d.y)
            .curve(curveBasis);

        const pathD = lineGen(points);
        if (!pathD) return [];

        // Create offscreen SVG path element
        const svg = document.createElementNS(
            'http://www.w3.org/2000/svg',
            'svg'
        );
        const path = document.createElementNS(
            'http://www.w3.org/2000/svg',
            'path'
        );
        path.setAttribute('d', pathD);
        svg.appendChild(path);

        const length = path.getTotalLength();
        const smoothPoints: [number, number][] = [];

        for (let i = 0; i <= resolution; i++) {
            const pt = path.getPointAtLength((i / resolution) * length);
            smoothPoints.push([pt.x, pt.y]);
        }

        return smoothPoints;
    }

    const trendlineLayer = useMemo(() => {
        if (
            !(
                !isSemanticAxesSubmitting &&
                semanticAxesActive &&
                formattedData.length > 0 &&
                xAxis === 'time'
            )
        )
            return null;
        if (!formattedData || formattedData.length === 0) return null;
        const grouped: Record<string, { x: number; y: number }[]> = {};
        for (const point of formattedData) {
            // Bucket by the real Object.date (the axis the server laid the
            // points out on), never the timeline slider value.
            const ts = getTimeAxisTimestamp(point);
            if (!Number.isFinite(ts)) continue;
            const date = new Date(ts);
            const bucket =
                timeWindow === 'months'
                    ? date.toISOString().slice(0, 7)
                    : date.getFullYear().toString();

            if (!grouped[bucket]) grouped[bucket] = [];
            grouped[bucket].push({ x: point.x, y: point.y });
        }

        const sortedBuckets = Object.keys(grouped).sort();
        if (sortedBuckets.length < 3) return null;

        const windowSize = 3;
        const averagedPoints: { x: number; y: number }[] = [];

        for (let i = 0; i < sortedBuckets.length; i++) {
            const windowBuckets = sortedBuckets.slice(
                Math.max(0, i - Math.floor(windowSize / 2)),
                i + Math.ceil(windowSize / 2)
            );

            const xVals: number[] = [];
            const yVals: number[] = [];

            for (const bucket of windowBuckets) {
                (grouped[bucket] || []).forEach((pt) => {
                    xVals.push(pt.x);
                    yVals.push(pt.y);
                });
            }
            if (xVals.length > 0 && yVals.length > 0) {
                const avgX = xVals.reduce((a, b) => a + b, 0) / xVals.length;
                const avgY = yVals.reduce((a, b) => a + b, 0) / yVals.length;
                averagedPoints.push({ x: avgX, y: avgY });
            }
        }

        if (averagedPoints.length < 3) return null;

        const smoothPoints = generateSmoothLine(averagedPoints, 100); // Use function above

        return new PathLayer({
            id: 'trendline-layer',
            data: [smoothPoints],
            getPath: (d) => d,
            getWidth: 4,
            getColor: canvasTextColor,
            rounded: true,
            widthMinPixels: 2,
            pickable: false,
        });
    }, [semanticAxesActive, xAxis, formattedData, timeWindow]);

    const clearSearch = () => {
        if (keepSearch) {
            return;
        }
        if (searchResult !== undefined) {
            setSearchResult(undefined);
            return;
        }
    };

    const layoutToLayersMap = {
        [DisplayModeOptions.TOPOLOGICAL_MAP]: [
            // QA-highlight document trace lines (null unless a chat answer's
            // highlight is active and multi-chunk documents exist). Drawn
            // first so the dots/thumbnails render on top.
            qaDocLineLayer,
            // Conversation lines of a mail landscape, under the dots.
            threadLinesLayer,
            threadFocusLayer,
            topologicalDataLayer,
            searchLayer,
            contourLayer,
            // Convergence Lens heatmap — above points and contours, below
            // thumbnails/labels. null unless the lens is toggled on with
            // exactly two datasets displayed. v1 scope: TOPOLOGICAL_MAP only.
            convergenceLayer,
            placeholderLayer,
            thumbnailLayer,
            hoveredThumbnailLayer,
            previewsLayer,
            hoveredTitleLayer,
            topicLayer,
        ],
        [DisplayModeOptions.ORGANIZED_GRID]: [
            ...topicsGridLayers,
            bucketLayers,
        ],
        [DisplayModeOptions.SEMANTIC_AXES]: [
            topologicalDataLayer,
            searchLayer,
            semanticAxesActive && xAxis === 'time'
                ? trendlineLayer
                : contourLayer,
            placeholderLayer,
            thumbnailLayer,
            hoveredThumbnailLayer,
            previewsLayer,
            hoveredTitleLayer,
            topicLayer,
        ],
        [DisplayModeOptions.SISTERS]:
            // The pickable chunk layers go LAST (deck.gl draws/picks later
            // layers on top) so thumbnails / placeholders / title previews
            // can't intercept chunk hover + click at inspection zoom.
            geometryMode === 'centroid'
                ? [
                    sisterCentroidLayer,
                    expandedSisterLinesLayer,
                    searchLayer,
                    contourLayer,
                    placeholderLayer,
                    thumbnailLayer,
                    hoveredThumbnailLayer,
                    previewsLayer,
                    hoveredTitleLayer,
                    topicLayer,
                    selectedSisterPointsLayer,
                    expandedSisterPointsLayer,
                ]
                : geometryMode === 'lines'
                ? [
                    sisterLinesAllLayer,
                    sisterSinglePointsLayer,
                    searchLayer,
                    contourLayer,
                    placeholderLayer,
                    thumbnailLayer,
                    hoveredThumbnailLayer,
                    previewsLayer,
                    hoveredTitleLayer,
                    topicLayer,
                    expandedSisterPointsLayer,
                ]
                : geometryMode === 'aligned'
                ? [
                    // Shared-baseline DTW layout — trajectories and chunks
                    // are NOT at UMAP positions, so the UMAP-anchored layers
                    // (contours, thumbnails, titles, topics) are omitted.
                    alignedAxesLayers,
                    alignedSisterLinesLayer,
                    alignedSisterPointsLayer,
                ]
                : [
                    sisterPolygonLayer,
                    sisterTwoPointLineLayer,
                    sisterSinglePointsLayer,
                    searchLayer,
                    contourLayer,
                    placeholderLayer,
                    thumbnailLayer,
                    hoveredThumbnailLayer,
                    previewsLayer,
                    hoveredTitleLayer,
                    topicLayer,
                    expandedSisterPointsLayer,
                ]


    };
    const inputLayers = ((layoutToLayersMap[displayMode] || []) as any[]).flat().filter(Boolean); // Flatten nested layer arrays (hierarchy labels) and filter out nulls
    // const { geometryMode } = useVisualizationConfigStore();

    return (
        <div className={className} onClick={clearSearch}>
            {isAddTopicInputVisible && (
                <form onSubmit={handleAddTopicSubmit}>
                    <input
                        autoFocus
                        className={`${styles.addTopicInput}`}
                        ref={addTopicInputRef}
                        type="text"
                        placeholder="Enter a new topic"
                        style={{
                            left: `${addTopicInputPosition[0]}px`,
                            top: `${addTopicInputPosition[1]}px`,
                        }}
                    />
                </form>
            )}
            {displayErrorMessage && (
                <div className={`${styles.errorMessage}`}>{errorMessage}</div>
            )}
            <DeckGL
                ref={visualizationRef}
                onLoad={handleVisualizationLoaded}
                controller={true}
                layers={inputLayers}
                views={view}
                viewState={safeViewState}
                onViewStateChange={({ viewState: nextViewState, interactionState }: ViewStateChangeParameters) => {
                    // Drop any stale transition props from the emitted viewState
                    // before storing it. Otherwise a transitionInterpolator left
                    // over from a programmatic fly-to (onDataClick, search,
                    // auto-center) gets re-applied on every user wheel/drag,
                    // restarting a 1s transition each frame — symptom is "bouncing"
                    // while zooming and a soft zoom-lock after clicking a point.
                    // Any in-flight transition continues normally; deck.gl tracks
                    // it from internal state, not from these props.
                    const {
                        transitionDuration: _td,
                        transitionInterpolator: _ti,
                        transitionEasing: _te,
                        ...rest
                    } = nextViewState as ViewState;
                    // Mark the view as "actively zooming" so handleHover knows
                    // to ignore the picking-buffer race between frames (see
                    // isZoomingRef in handleHover above).
                    isZoomingRef.current = true;
                    if (zoomingTimeoutRef.current) clearTimeout(zoomingTimeoutRef.current);
                    zoomingTimeoutRef.current = setTimeout(() => {
                        isZoomingRef.current = false;
                    }, 200);
                    // Belt-and-suspenders zoom clamp. viewState.maxZoom is
                    // honoured by the controller, but a few code paths
                    // (programmatic flyTo, search zoom) can briefly push
                    // zoom past it; clamp here so the cap is non-negotiable.
                    if ((rest as ViewState).zoom > computedMaxZoom) {
                        (rest as ViewState).zoom = computedMaxZoom;
                    }
                    // Sticky auto-center: while wheel-zooming past the
                    // auto-center threshold, hold the camera locked on
                    // the thumbnail the auto-center effect picked. Each
                    // wheel tick otherwise nudges target toward the
                    // cursor, so the focused thumbnail drifts off-screen
                    // as the user keeps zooming in (the user reported
                    // this as "able to zoom past the thumbnail"). Pan
                    // (isDragging without isZooming) is exempt: it
                    // CLEARS the lock so the next wheel-zoom re-runs
                    // the auto-center effect against the new viewport
                    // centre — i.e. drag to switch focus, scroll to
                    // zoom into the focused thumbnail.
                    if (
                        interactionState?.isZooming &&
                        autoCenterTargetRef.current &&
                        (rest as ViewState).zoom > autoCenterThreshold
                    ) {
                        (rest as ViewState).target = [
                            autoCenterTargetRef.current[0],
                            autoCenterTargetRef.current[1],
                            0,
                        ];
                    } else if (interactionState?.isDragging) {
                        autoCenteredRef.current = false;
                        autoCenterTargetRef.current = null;
                    }
                    {
                        const next = rest as ViewState & { target?: number[]; zoom?: number };
                        const ok =
                            Number.isFinite(next.zoom as number) &&
                            (!Array.isArray(next.target) || next.target.slice(0, 2).every(Number.isFinite));
                        if (ok) setViewState(rest as ViewState);
                    }

                    // map.interaction telemetry: only user-driven pans/zooms
                    // count (programmatic fly-to / search transitions set
                    // inTransition, not isDragging/isZooming/isPanning).
                    // Collapse a continuous burst into one event emitted 2 s
                    // after activity quiets, carrying the final zoom and the
                    // burst duration.
                    const userDriven =
                        interactionState?.isZooming ||
                        interactionState?.isDragging ||
                        interactionState?.isPanning;
                    if (userDriven) {
                        userHasInteractedRef.current = true;
                        const now = Date.now();
                        if (mapBurstStartRef.current === null) {
                            mapBurstStartRef.current = now;
                        }
                        mapBurstLastTsRef.current = now;
                        mapBurstZoomRef.current = (rest as ViewState)
                            .zoom as number;
                        if (mapBurstTimerRef.current) {
                            clearTimeout(mapBurstTimerRef.current);
                        }
                        mapBurstTimerRef.current = setTimeout(() => {
                            const start =
                                mapBurstStartRef.current ??
                                mapBurstLastTsRef.current;
                            const duration = Math.max(
                                0,
                                mapBurstLastTsRef.current - start
                            );
                            emitTelemetryEvent({
                                name: 'map.interaction',
                                payload: {
                                    type: 'pan_zoom',
                                    zoom_level_after: Number(
                                        mapBurstZoomRef.current.toFixed(3)
                                    ),
                                    duration_ms: duration,
                                },
                            });
                            mapBurstStartRef.current = null;
                        }, 2000);
                    }
                }}
                getTooltip={({ object, layer }) => {
                    if (!object || !layer) return null;
                    // Sisters view: chunk points name the chunk; group
                    // geometry names the group and its chunk count.
                    if (
                        layer.id === 'expanded-sister-points-layer' ||
                        layer.id === 'selected-sister-points-layer' ||
                        layer.id === 'sister-aligned-points-layer'
                    ) {
                        const t = object.title ?? object.item?.title;
                        return t ? `${t}` : null;
                    }
                    if (SISTER_GEOMETRY_LAYER_IDS.has(layer.id)) {
                        if (!object.title) return null;
                        const count =
                            sisterMembersByGroupId.get(String(object.id))
                                ?.length ?? 1;
                        return count > 1
                            ? `${object.title} — ${count} chunks`
                            : `${object.title}`;
                    }
                    if (layer.id == 'data-layer' || layer.id == 'previews-layer') {
                        // Same gating as handleHover: hidden / unselected
                        // points show no tooltip. (The hover handler used to
                        // enforce this by re-setting getTooltip through
                        // deck.setProps on every pointer event.)
                        if (
                            isPointHidden(object) ||
                            (isTopicSelected && !selectedObjectIds.has(object.id))
                        ) {
                            return null;
                        }
                        // Dots keep their historical "Title: …" wording.
                        if (layer.id == 'data-layer') {
                            return `Title: ${object.title}`;
                        }
                        // A chunk of a QA-highlighted multi-chunk document:
                        // name the document and its chunk count.
                        const g =
                            object.id != null
                                ? qaDocByObjectId.get(object.id)
                                : undefined;
                        if (g) {
                            return `${object.title} — 1 of ${g.count} chunks of this document`;
                        }
                        return `${object.title}`;
                    }
                    return null;
                }}
                getCursor={({ isDragging }) => {
                    if (isDragging) {
                        return 'grabbing';
                    } else if (
                        hoveredObject &&
                        (hoveredObject.layer.id === 'data-layer' ||
                            hoveredObject.layer.id === 'topics-layer' ||
                            cursorLayerIds.current.has(hoveredObject.layer.id))
                    ) {
                        return 'pointer';
                    } else {
                        return 'grab'; // Or 'default', depending on your preference
                    }
                }}
                onClick={(info, event) => {
                    setDisplayErrorMessage(false);

                    // ✅ New: if click is on background (no object), clear selected topics
                    if (!info?.object) {
                        if (enableTopicSelection) {
                            setSelectedTopics([]);
                            setSelectedObjectIds(new Set());
                        }
                    }
                    // remove the input element if you don't click on the the add icon
                    if (info?.layer?.id !== addIconLayerId) {
                        setIsAddTopicInputVisible(false);
                    }
                    // move the input element to the add icon
                    if (info?.layer?.id == addIconLayerId && event?.center) {
                        const { x, y } = event.center;
                        setAddTopicInputPosition([x, y + 10]);
                    }
                }}
            />
            {lassoSelected && (
                <Lasso
                    deckRef={visualizationRef}
                    data={dataInView}
                    onComplete={handleLassoComplete}
                    theme={theme}
                />
            )}
            {boxSelectSelected && (
                <BoundingBox
                    deckRef={visualizationRef}
                    data={dataInView}
                    onComplete={handleLassoComplete}
                    theme={theme}
                />
            )}
            {IS_MIRROR && mirrorOverview && !semanticAxesActive && (
                <MirrorMapLabels
                    clusters={mirrorOverview.clusters}
                    viewState={safeViewState}
                    width={windowSize.width ?? 0}
                    height={windowSize.height ?? 0}
                />
            )}
            <SelectionConnector
                deckRef={visualizationRef}
                selectedPointWorldPos={selectedPointWorldPos}
                viewState={safeViewState}
            />
        </div>
    );
};

export default Visualization;

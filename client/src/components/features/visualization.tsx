'use client';

import dynamic from 'next/dynamic';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import BottomNav from '@/components/BottomNav';
import ComparativeDatasetPanel from '@/components/ComparativeDatasetPanel';
import Legend from '@/components/Legend';
import Loading from '@/components/Loading';
import MetadataFilters from '@/components/MetadataFilters';
import Qa from '@/components/Qa';
import Search from '@/components/Search';
import SelectionPanel from '@/components/SelectionPanel';
import MirrorMapHud from '@/components/brand/mirror/MapHud';
import MirrorEngineSlot from '@/components/brand/mirror/EngineSlot';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import ProjectionTransform from '@/components/ProjectionTransform';
import Settings from '@/components/Settings';
import Sidebar from '@/components/Sidebar';
import SummaryMap from '@/components/SummaryMap';
import TopNav from '@/components/TopNav';
import Toolbar from '@/components/Toolbar';
import MobileToolbar from '@/components/MobileToolbar';
import MobileSelection from '@/components/MobileSelection';
import ListView from '@/components/ListView';
import FormattedData from '@/components/Visualization/types/FormattedData';

import styles from '@/styles/Home.module.css';
import Data from '@/types/Data';
import DataBounds from '@/types/DataBounds';
import Dataset from '@/types/Dataset';
import FullData from '@/types/FullData';
import Topic from '@/types/Topic';
import { DeckGLRef } from '@deck.gl/react';

import * as d3 from 'd3-scale-chromatic';
import { useDatasetUpdates, DatasetProgress } from '@/hooks/useDatasetUpdates';
import { useProgressiveLoading } from '@/hooks/useProgressiveLoading';
import { mergeOverview } from '@/components/Visualization/utils/mergeOverview';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import api from '@/lib/api';
import { applyAgentActions } from '@/lib/applyUiActions';
import { useAgentActionsStore } from '@/stores/useAgentActionsStore';
import { TopicRef } from '@/types/QaSearchResult';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useTopicManagementStore } from '@/stores/useTopicManagementStore';

import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useSemanticAxesStore } from '@/stores/useSemanticAxesStore';
import { useToolSelectionStore } from '@/stores/useToolSelectionStore';
import { useTableViewStore } from '@/stores/useTableViewStore';
import { fieldValueCount, getMinMaxYears, resolveTimelineFieldByName } from '@/utils/timeline';
import { resolveDefaultColorBy } from '@/utils/colorBy';
import { useMetadataFields, useRequireMetadataFields } from '@/hooks/useMetadataFields';
import { DisplayModeOptions } from '@/components/Settings/types/DisplayMode';
import { useAddDatasets } from '@/hooks/useAddDatasets';
import { useCombineSpaces } from '@/hooks/useCombineSpaces';
import { useColorMaps } from '@/hooks/useColorMaps';
import { useThrottledValue } from '@/hooks/useThrottledValue';
import { useClusterLabels } from '@/hooks/useClusterLabels';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useLatentManipulationStore } from '@/stores/useLatentManipulationStore';
import { useKioskTelemetry } from '@/hooks/useKioskTelemetry';
import { useTelemetryConsent } from '@/hooks/useTelemetryConsent';
import {
    useKioskTelemetryStore,
    getAttributeTrigger,
} from '@/stores/useKioskTelemetryStore';
import TelemetryConsent from '@/components/TelemetryConsent';

const Visualization = dynamic(() => import('@/components/Visualization'), {
    ssr: false,
});

const colorSchemes: Record<string, (t: number) => string> = {
    Rainbow: d3.interpolateRainbow,
    Viridis: d3.interpolateViridis,
    Plasma: d3.interpolatePlasma,
    Inferno: d3.interpolateInferno,
    Magma: d3.interpolateMagma,
    Turbo: d3.interpolateTurbo,
    Warm: d3.interpolateWarm,
    Cool: d3.interpolateCool,
    Sinebow: d3.interpolateSinebow,
    Spectral: d3.interpolateSpectral,
};

interface DatasetClientProps {
    dataset: Dataset;
    dataPoints: Data[];
    topics: Topic[];
    metadata: any[];
    bounds: DataBounds | null;
    searchParams: { [key: string]: string | string[] | undefined };
}

// The heavy payloads load browser-side (not via SSR), so they traverse the
// browser->API path, which a deployment's proxy/TLS can route differently
// than the server->API path used for the dataset record in the Server
// Component. Two failure modes are otherwise invisible (no app-server error,
// no browser console error — react-query swallows the throw into `isError`):
//   1. the request 4xx/5xxs (api.get throws), or
//   2. a proxy/redirect returns an HTML page with a 200 — api.get hands that
//      HTML back as a raw string (see api.ts: non-JSON content types are
//      returned as text), which would then reach the renderer masquerading
//      as the payload.
// Guard the shape per-endpoint so either mode fails loudly with an
// actionable message instead of a blank "Failed to load" or a cryptic
// downstream crash.
async function fetchArray<T>(path: string, label: string): Promise<T[]> {
    let result: unknown;
    try {
        result = await api.get<T[]>(path);
    } catch (e: any) {
        throw new Error(
            `${label} request failed (GET ${path}): ` +
                `${e?.status ? `HTTP ${e.status} — ` : ''}${e?.message ?? e}`
        );
    }
    if (!Array.isArray(result)) {
        const preview =
            typeof result === 'string'
                ? `"${result.slice(0, 80).replace(/\s+/g, ' ')}…"`
                : typeof result;
        throw new Error(
            `${label} did not return a JSON array (GET ${path}); got ${preview}. ` +
                `The browser->API request likely hit an HTML/redirect page — verify ` +
                `NEXT_PUBLIC_API_URL and that the proxy routes this path to the app server.`
        );
    }
    return result as T[];
}

type KioskMode = 'chat' | 'full';

function resolveKioskMode(
    searchParams: { [key: string]: string | string[] | undefined } | undefined
): KioskMode {
    const raw = searchParams?.kiosk;
    const value = Array.isArray(raw) ? raw[0] : raw;
    return value === 'chat' ? 'chat' : 'full';
}

function resolveVisitorId(
    searchParams: { [key: string]: string | string[] | undefined } | undefined
): string | null {
    const raw = searchParams?.visitor_id;
    const value = Array.isArray(raw) ? raw[0] : raw;
    if (!value) return null;
    return /^[A-Za-z0-9_-]{1,128}$/.test(value) ? value : null;
}

export default function DatasetViz({
    dataset,
    dataPoints: initialDataPoints,
    topics: initialTopics,
    metadata: initialMetadata,
    bounds,
    searchParams,
}: DatasetClientProps) {
    const router = useRouter();
    const kioskMode = resolveKioskMode(searchParams);
    const visitorId = resolveVisitorId(searchParams);
    const rawKioskParam = Array.isArray(searchParams?.kiosk)
        ? searchParams?.kiosk[0]
        : searchParams?.kiosk;
    const kioskActive =
        visitorId !== null &&
        (kioskMode === 'chat' || rawKioskParam === 'full');
    const { tier: consentTier, choose: chooseConsent, needsDecision } =
        useTelemetryConsent(kioskActive);
    const { emit: emitTelemetryEvent } = useKioskTelemetry({
        visitorId,
        kioskMode,
        datasetId: dataset.id,
        consentTier,
        // Reliable session boundary: the hook emits this once on tab
        // close / navigation / unmount and flushes it via sendBeacon.
        // Gated to real kiosk sessions so it pairs with session.start.
        finalEvent: kioskActive ? { name: 'session.end' } : undefined,
    });
    // const { data: datasets, isLoading: isLoadingDatasets } = useQuery({
    //     queryKey: ['datasets'],
    //     queryFn: () => api.get<Dataset[]>('/dataset'),
    // });

    const { data: datasets, isLoading: isLoadingDatasets } = useQuery({
        queryKey: ['datasets'],
        queryFn: () => api.get<Dataset[]>('/dataset'),
    });

    const { addDatasets, isLoading: isAddingDatasets } = useAddDatasets({
        datasetId: dataset.id,
    });

    const { combineSpaces } = useCombineSpaces();
    const { isMobileLandscape } = useIsMobile();

    // Store subscriptions use selectors. This component renders the whole
    // page; a whole-store subscription re-rendered every panel on every write
    // to any field — e.g. the map's hoveredLegendKey on each hover and
    // timelineRange on each slider tick.
    // UI Panel store
    const listViewSelected = useUIPanelStore((s) => s.listViewSelected);
    const setSelectionPanelOpen = useUIPanelStore((s) => s.setSelectionPanelOpen);
    const closeAllPanels = useUIPanelStore((s) => s.closeAllPanels);
    const setQaSelected = useUIPanelStore((s) => s.setQaSelected);
    const setComparativeDatasetPanelOpen = useUIPanelStore(
        (s) => s.setComparativeDatasetPanelOpen
    );

    // Chat-only kiosk mode: force the Q&A panel open. The conditional JSX
    // below skips rendering the rest of the UI; this just guarantees the
    // ToolbarPanel inside <Qa> reports `panelOpen` so its internal layout
    // engages.
    //
    // kiosk=full (param explicitly present): default the Chat panel open on
    // initial load. Runs once on mount since the deps are stable, so the user
    // can still close it afterwards. Gated on the raw param rather than
    // kioskMode, which defaults to 'full' even on ordinary page loads.
    useEffect(() => {
        if (kioskMode === 'chat' || rawKioskParam === 'full') {
            setQaSelected(true);
        }
    }, [kioskMode, rawKioskParam, setQaSelected]);

    // One session.start event per mounted kiosk session. The paired
    // session.end is owned by useKioskTelemetry (via finalEvent) so it fires
    // reliably on tab close via sendBeacon, not just on a soft unmount.
    useEffect(() => {
        if (!kioskActive || consentTier === null || consentTier === 'none')
            return;
        emitTelemetryEvent({ name: 'session.start' });
    }, [kioskActive, consentTier, emitTelemetryEvent]);

    // Publish the live batching emitter to the global telemetry store so the
    // deeply-nested map / search / selection surfaces can emit without prop
    // drilling. Cleared (→ no-op) outside a kiosk session so ordinary page
    // loads never emit. See useKioskTelemetryStore.
    const setTelemetryEmitter = useKioskTelemetryStore((s) => s.setEmitter);
    useEffect(() => {
        setTelemetryEmitter(kioskActive ? emitTelemetryEvent : null);
        return () => setTelemetryEmitter(null);
    }, [kioskActive, emitTelemetryEvent, setTelemetryEmitter]);

    // focus.changed — tab visibility transitions. Module-locals track the last
    // *emitted* state and its timestamp so we always report alternating
    // gained/lost transitions with the dwell time in the previous state.
    // Sub-250 ms flips (dev-tools, browser chrome) are skipped and collapse
    // into the next valid transition. Nice-to-have signal; never load-bearing.
    useEffect(() => {
        if (!kioskActive || consentTier === null || consentTier === 'none')
            return;
        let lastState: 'gained' | 'lost' =
            typeof document !== 'undefined' && document.hidden
                ? 'lost'
                : 'gained';
        let lastTs = Date.now();
        let firstEmit = true;
        const handler = () => {
            const nextState: 'gained' | 'lost' = document.hidden
                ? 'lost'
                : 'gained';
            if (nextState === lastState) return;
            const now = Date.now();
            const elapsed = now - lastTs;
            if (elapsed < 250) return; // skip rapid flip; collapse into next
            emitTelemetryEvent({
                name: 'focus.changed',
                payload: {
                    state: nextState,
                    time_in_prev_state_ms: firstEmit ? 0 : elapsed,
                },
            });
            lastState = nextState;
            lastTs = now;
            firstEmit = false;
        };
        document.addEventListener('visibilitychange', handler);
        return () =>
            document.removeEventListener('visibilitychange', handler);
    }, [kioskActive, consentTier, emitTelemetryEvent]);

    // map.attribute_changed — observe the data-driven map view settings
    // centrally via the config store. One funnel for both user clicks and
    // chat-agent-driven mutations; the `trigger` is read from the marker that
    // applyUiActions sets around its synchronous updates (see below).
    useEffect(() => {
        if (!kioskActive || consentTier === null || consentTier === 'none')
            return;
        const emitAttr = (
            attribute: string,
            valueAfter: unknown,
            valueBefore: unknown
        ) => {
            emitTelemetryEvent({
                name: 'map.attribute_changed',
                payload: {
                    attribute,
                    value_after: String(valueAfter ?? 'none') || 'none',
                    value_before: String(valueBefore ?? 'none') || 'none',
                    trigger: getAttributeTrigger(),
                },
            });
        };
        const unsub = useVisualizationConfigStore.subscribe(
            (state, prev) => {
                if (state.sizeByField !== prev.sizeByField) {
                    emitAttr('size_by', state.sizeByField, prev.sizeByField);
                }
                if (state.colorByField !== prev.colorByField) {
                    emitAttr('color_by', state.colorByField, prev.colorByField);
                }
                if (
                    state.forceThumbnailsVisible !== prev.forceThumbnailsVisible
                ) {
                    emitAttr(
                        'thumbnails',
                        state.forceThumbnailsVisible,
                        prev.forceThumbnailsVisible
                    );
                }
                if (state.snapToGrid !== prev.snapToGrid) {
                    emitAttr('snap_to_grid', state.snapToGrid, prev.snapToGrid);
                }
            }
        );
        return unsub;
    }, [kioskActive, consentTier, emitTelemetryEvent]);

    // Recipe state (shared between SelectionPanel and Sidebar)
    const [generationRecipe, setGenerationRecipe] = useState<FullData[]>([]);
    const [considerationDict, setConsiderationDict] = useState(
        new Map<string, string>()
    );

    // Comparative dataset selection state (shared between TopNav and ComparativeDatasetPanel)
    const [selectedDatasets, setSelectedDatasets] = useState<number[]>([]);

    // ?overlay=<slug> search params: auto-overlay those datasets on load.
    // Written by ComparativeDatasetPanel's "Make base map" (invert) button so
    // the former base map comes back as an overlay on the new base's page.
    const overlaySlugs = useMemo(() => {
        const raw = searchParams.overlay;
        if (!raw) return [] as string[];
        return (Array.isArray(raw) ? raw : [raw]).filter(Boolean);
    }, [searchParams.overlay]);

    // Applied once per mount — datasets refetches (e.g. on window refocus)
    // must not clobber overlay changes the user has made since.
    const overlayParamApplied = useRef(false);
    useEffect(() => {
        return () => {
            overlayParamApplied.current = false;
        };
    }, []);
    useEffect(() => {
        if (overlayParamApplied.current) return;
        if (kioskMode === 'chat') return;
        if (overlaySlugs.length === 0 || !datasets) return;
        overlayParamApplied.current = true;
        const overlayIds = Array.from(
            new Set(
                overlaySlugs
                    .map((slug) => datasets.find((d) => d.slug === slug)?.id)
                    .filter(
                        (id): id is number =>
                            id !== undefined && id !== dataset.id
                    )
            )
        );
        if (overlayIds.length === 0) return;
        setSelectedDatasets(overlayIds);
        addDatasets(overlayIds);
        // Open the panel so the swapped base/overlay arrangement is visible.
        setComparativeDatasetPanelOpen(true);
    }, [
        overlaySlugs,
        datasets,
        dataset.id,
        kioskMode,
        addDatasets,
        setComparativeDatasetPanelOpen,
    ]);

    // Sync status for live folder updates — initialize from dataset status
    const [syncStatus, setSyncStatus] = useState<'synced' | 'processing'>(
        dataset.status === 'updating' ? 'processing' : 'synced'
    );
    const [processingProgress, setProcessingProgress] = useState<DatasetProgress | null>(null);

    // Timeline store
    const minMaxYears = useTimelineStore((s) => s.minMaxYears);
    const timelineMode = useTimelineStore((s) => s.timelineMode);
    const initializeTimeline = useTimelineStore((s) => s.initializeTimeline);
    const resetTimeline = useTimelineStore((s) => s.resetTimeline);
    const timelineField = useTimelineStore((s) => s.timelineField);
    const timelineFieldData = useTimelineStore((s) => s.timelineFieldData);
    const timelineValueMap = useTimelineStore((s) => s.timelineValueMap);

    // Visualization Selection store
    const sidebarObject = useVisualizationSelectionStore((s) => s.sidebarObject);
    const setSidebarObject = useVisualizationSelectionStore((s) => s.setSidebarObject);
    const clearAllSelections = useVisualizationSelectionStore(
        (s) => s.clearAllSelections
    );
    const setSelectedObjectIds = useVisualizationSelectionStore(
        (s) => s.setSelectedObjectIds
    );

    // Topic Management store
    const setUpdateFunctions = useTopicManagementStore((s) => s.setUpdateFunctions);
    const initializeClusterListFromData = useTopicManagementStore(
        (s) => s.initializeClusterListFromData
    );
    const resetAllTopicState = useTopicManagementStore((s) => s.resetAllTopicState);

    // Visualization Data store
    const dataPoints = useVisualizationDataStore((s) => s.dataPoints);
    const setDataPoints = useVisualizationDataStore((s) => s.setDataPoints);
    const dataInView = useVisualizationDataStore((s) => s.dataInView);
    const initializeData = useVisualizationDataStore((s) => s.initializeData);
    const displayedDatasetIds = useVisualizationDataStore(
        (s) => s.displayedDatasetIds
    );
    const resetVisualizationData = useVisualizationDataStore((s) => s.resetStore);

    // Compute isMultiDataset from displayedDatasetIds (reactive, unlike the getter)
    const isMultiDataset = displayedDatasetIds.length > 1;

    // Loading State store
    const loadingModalOpen = useLoadingStateStore((s) => s.loadingModalOpen);
    const setLoadingModalOpen = useLoadingStateStore((s) => s.setLoadingModalOpen);
    const visualizationLoaded = useLoadingStateStore((s) => s.visualizationLoaded);
    const setVisualizationLoaded = useLoadingStateStore(
        (s) => s.setVisualizationLoaded
    );
    const startInitialLoading = useLoadingStateStore((s) => s.startInitialLoading);
    const resetAllLoading = useLoadingStateStore((s) => s.resetAllLoading);

    const resetSearchQA = useSearchQAStore((s) => s.clearAllResults);
    const setFocusObjectId = useSearchQAStore((s) => s.setFocusObjectId);
    const qaSearchResults = useSearchQAStore((s) => s.qaSearchResults);
    const resetQaResults = useSearchQAStore((s) => s.resetQaResults);

    const resetSemanticAxes = useSemanticAxesStore((s) => s.resetSemanticAxes);

    const clearAllTools = useToolSelectionStore((s) => s.clearAllTools);

    const clearColumns = useTableViewStore((s) => s.clearColumns);

    const resetVisualizationConfig = useVisualizationConfigStore(
        (s) => s.resetToDefaults
    );
    const clusteringViewMethod = useVisualizationConfigStore(
        (s) => s.clusteringViewMethod
    );

    // Active concept variant's reducer_id (when latent manipulation panel is in use).
    // Subscribing to kValue + variants ensures the labels swap as the slider moves
    // across a bracket midpoint.
    const _latentConceptId = useLatentManipulationStore((s) => s.activeConceptId);
    const _latentK = useLatentManipulationStore((s) => s.kValue);
    const _latentVariants = useLatentManipulationStore((s) => s.variants);
    const activeVariantReducerId = useMemo(() => {
        return useLatentManipulationStore.getState().getActiveReducerId();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [_latentConceptId, _latentK, _latentVariants]);

    // Fetch cluster labels for the legend (HDBSCAN hierarchy). When a concept
    // is active, scope to the bracketing variant's reducer so labels swap as
    // the user drags the slider.
    const { clusterLabels } = useClusterLabels(
        dataset.id,
        clusteringViewMethod,
        clusteringViewMethod === 'hdbscan',
        undefined,
        activeVariantReducerId
    );

    // Track atlas version to trigger thumbnail refetch after processing
    const [atlasVersion, setAtlasVersion] = useState(0);

    const queryClient = useQueryClient();

    // Shared helper to refetch dataset data and refresh the visualization
    const refreshDataset = useCallback(async () => {
        if (!dataset.slug) return;
        try {
            const [newDataPoints, newTopics] = await Promise.all([
                api.get<Data[]>(`/dataset/slug/${dataset.slug}/data`),
                api.get<Topic[]>(`/dataset/slug/${dataset.slug}/topics`),
            ]);
            const newMaxDate = getMinMaxYears(newDataPoints)?.max ?? Infinity;
            initializeData(newDataPoints, newMaxDate);
            initializeTimeline(newDataPoints);
            initializeClusterListFromData(newDataPoints);
            // A reprocess regenerates topics; without this the map keeps
            // rendering the pre-reprocess labels until a full page reload.
            // Topics render from the ['topics', slug] query (fetched
            // client-side off the SSR path), so push the fresh labels into
            // that cache entry.
            queryClient.setQueryData(['topics', dataset.slug], newTopics);
            setAtlasVersion((v) => v + 1);
        } catch (error) {
            console.error('Failed to refresh dataset:', error);
        }
    }, [dataset.slug, initializeData, initializeTimeline, initializeClusterListFromData, queryClient]);

    const { updateClusterList, updateKMeans } = useDatasetUpdates({
        datasetId: dataset.id,
        onProcessingComplete: async (success: boolean) => {
            setSyncStatus('synced');
            setProcessingProgress(null);
            if (success) await refreshDataset();
        },
        onDeletedFiles: async () => {
            await refreshDataset();
        },
        onProcessingStart: () => {
            setSyncStatus('processing');
        },
        onProgressUpdate: (progress) => {
            setSyncStatus('processing');
            setProcessingProgress(progress);
        },
    });

    const {
        isComplete: streamComplete,
        error: streamError,
        retry: retryStream,
    } = useProgressiveLoading(dataset.slug ?? '', bounds, !!dataset.slug);
    // A failed stream is not "streaming" — without the !error guard the
    // spinner and throttles would stay on forever after a mid-stream error.
    const isStreaming =
        !!dataset.slug &&
        !streamComplete &&
        !streamError &&
        (bounds?.total ?? 0) > 0;

    useEffect(() => {
        return () => {
            resetVisualizationData();
            resetAllTopicState();
            resetSearchQA();
            closeAllPanels();
            resetTimeline();
            clearAllSelections();
            resetVisualizationConfig();
            resetAllLoading();
            resetSemanticAxes();
            clearAllTools();
            clearColumns();
            // Drop the agent-action undo snapshot — it references this
            // dataset's stores/data and must not leak into the next map.
            useAgentActionsStore.getState().reset();
        };
    }, []);

    // Initialize loading state when component mounts
    useEffect(() => {
        startInitialLoading('Loading visualization...');
    }, [startInitialLoading]);

    // Latent manipulation: when a concept is active, replace dataPoints with
    // the interpolated coordinates from the bracketing variants. When the
    // concept is deactivated, restore the original (initialDataPoints) view.
    const latentActiveConceptId = useLatentManipulationStore(
        (s) => s.activeConceptId
    );
    const latentKValue = useLatentManipulationStore((s) => s.kValue);
    const latentVariantData = useLatentManipulationStore((s) => s.variantData);
    const latentVariants = useLatentManipulationStore((s) => s.variants);
    useEffect(() => {
        if (latentActiveConceptId === null) {
            const { initialDataPoints, dataPoints: current } =
                useVisualizationDataStore.getState();
            // Only restore if we ourselves overrode — i.e. current points
            // don't match the original. This avoids clobbering refreshes.
            if (
                initialDataPoints.length > 0 &&
                current.length === initialDataPoints.length &&
                current !== initialDataPoints
            ) {
                setDataPoints(initialDataPoints);
            }
            return;
        }
        const { getInterpolatedView } = useLatentManipulationStore.getState();
        const view = getInterpolatedView();
        if (view.data && view.data.length > 0) {
            setDataPoints(view.data);
        }
    }, [
        latentActiveConceptId,
        latentKValue,
        latentVariantData,
        latentVariants,
        setDataPoints,
    ]);

    const targetDatasetId = dataset?.id;
    const keepSearch = searchParams.keepSearch === 'true';

    // Stable identity: it is a dependency of the map's layer memos.
    const handleSetSidebarObject = useCallback(
        (item: FullData | undefined) => {
            setSidebarObject(item);
            setSelectionPanelOpen(true);
        },
        [setSidebarObject, setSelectionPanelOpen]
    );

    // Inline Q&A citation → select that object, identical to clicking its
    // point on the map: Visualization consumes focusObjectId and runs the
    // canonical onDataClick (camera fly-to + /object fetch + Selection panel).
    const handleCitationClick = useCallback(
        (objectId: number) => {
            setFocusObjectId(objectId);
        },
        [setFocusObjectId]
    );

    // Apply the agent's declarative view-control directives (timeline, color,
    // size, filters, semantic search, semantic axes, …) whenever a new Q&A
    // result arrives (ADR-062 / ADR-065). Cited-point highlight and citation
    // camera fly-to are handled elsewhere; this covers the view-state actions
    // only.
    //
    // Gated to the `full` kiosk mode — the `chat` mode has no map (and the server
    // never emits ui_actions there). Runs ONLY when the answer carries explicit
    // view actions; pure-text / highlight-only answers and the /qa-search
    // fallback leave the map untouched. applyAgentActions snapshots the
    // current view first (for the chat's Undo button), resets the map to its
    // neutral on-load baseline, then applies the directives — tagging tracked
    // store mutations as chat-agent-driven for telemetry.
    useEffect(() => {
        if (kioskMode !== 'full') return;
        const actions = qaSearchResults?.ui_actions;
        if (!actions || actions.length === 0) return;
        void applyAgentActions(actions, {
            dataset,
            topObjectIds: qaSearchResults?.top_object_ids,
            // Any ?kiosk= session locks most Toolbar panels
            // (useKioskLockdown) — panel/navigation directives follow suit.
            kioskLocked: rawKioskParam !== undefined,
            navigate: (slug: string) => router.push('/' + slug),
        });
    }, [qaSearchResults, kioskMode, dataset, rawKioskParam, router]);

    // Click an inline topic chip → isolate that cluster's member points.
    // The cited-docs QA highlight (qaSearchResults.top_object_ids) takes
    // priority over topic selection in the map's getFillColor, so leaving it
    // set would mask this click. Clear it first, then highlight the topic's
    // members via the standard topic-selection path (dims non-members).
    // resetQaResults restores the placeholder answer, so the Qa effect does
    // NOT re-push a duplicate chat entry, and the chat history is untouched.
    // Clicking the same pill again clears the selection, matching the
    // toggle semantics of clicking the topic title on the map itself.
    const handleTopicClick = useCallback(
        (topic: TopicRef) => {
            if (!topic.object_ids || topic.object_ids.length === 0) return;
            const currentIds =
                useVisualizationSelectionStore.getState().selectedObjectIds;
            const alreadySelected =
                currentIds.size === topic.object_ids.length &&
                topic.object_ids.every((id) => currentIds.has(id));
            if (alreadySelected) {
                setSelectedObjectIds(new Set());
                return;
            }
            resetQaResults();
            setSelectedObjectIds(new Set(topic.object_ids));
        },
        [resetQaResults, setSelectedObjectIds]
    );

    // Client-side metadata fetch — moved off the blocking SSR path so a slow
    // /metadata call no longer gates first paint. The full field-oriented
    // response feeds the Toolbar / ListView per-object maps, the Legend, and
    // (filtered) the Color By dropdown.
    // Lazy: a summary of every field now, a field's values only once
    // something below needs them (see useMetadataFields). The merged array
    // keeps the full document's shape for every consumer.
    const { metadata, metadataLoading: summaryLoading } = useMetadataFields(
        dataset.slug ?? undefined,
        initialMetadata
    );
    // The SSR path hands the map an empty field list, so until the summary
    // settles the timeline picker has nothing to classify; tell it so.
    const metadataLoading =
        summaryLoading &&
        !(Array.isArray(initialMetadata) && initialMetadata.length > 0);

    // What needs values right now. Each key composes independently and
    // clears when the need goes away; `'all'` (list view / CSV export)
    // sticks for the rest of the session (see the list-view effect below).
    const colorByFieldForValues = useVisualizationConfigStore((s) => s.colorByField);
    const sizeByFieldForValues = useVisualizationConfigStore((s) => s.sizeByField);
    const displayModeForValues = useVisualizationConfigStore((s) => s.displayMode);
    const isMetadataColorField = (name: string | null | undefined) =>
        !!name &&
        name !== 'cluster' &&
        name !== 'group' &&
        name !== 'cluster_topic' &&
        !name.startsWith('Cosine: ');
    useRequireMetadataFields(
        'colorBy',
        isMetadataColorField(colorByFieldForValues) ? [colorByFieldForValues as string] : null
    );
    useRequireMetadataFields(
        'sizeBy',
        sizeByFieldForValues && sizeByFieldForValues !== 'none' ? [sizeByFieldForValues] : null
    );
    useRequireMetadataFields('timeline', timelineField ? [timelineField] : null);
    useRequireMetadataFields(
        'traj',
        displayModeForValues === DisplayModeOptions.SISTERS ? ['traj_step', 'traj_deviation'] : null
    );
    // The list view (and the CSV export fed from it) shows every column:
    // once opened, keep everything loaded so the export never loses
    // columns after the view is closed again.
    const [everyFieldWanted, setEveryFieldWanted] = useState(false);
    useEffect(() => {
        if (listViewSelected) setEveryFieldWanted(true);
    }, [listViewSelected]);
    useRequireMetadataFields('listView', everyFieldWanted ? 'all' : null);

    // ADR-075: the owner's persisted timeline field is the dataset default.
    // Applied as 'default' so it never clobbers a viewer's session choice.
    useEffect(() => {
        useTimelineStore
            .getState()
            .setTimelineField(
                dataset.settings?.timeline_field ?? null,
                'default',
                dataset.id
            );
    }, [dataset.id, dataset.settings?.timeline_field]);

    // Resolve the selected field against the (possibly refetched) metadata
    // into an object_id → slider value map. Only the map is recomputed here
    // — the selection itself is never touched, so a react-query refetch
    // cannot undo a viewer's choice.
    useEffect(() => {
        useTimelineStore
            .getState()
            .setTimelineFieldData(
                resolveTimelineFieldByName(metadata, timelineField)
            );
    }, [metadata, timelineField]);

    // Topics likewise fetched client-side so they don't block first paint.
    // They render as on-map labels, which aren't needed for the initial shell.
    const { data: fetchedTopics } = useQuery({
        queryKey: ['topics', dataset.slug],
        queryFn: () =>
            fetchArray<Topic>(`/dataset/slug/${dataset.slug}/topics`, 'Topics'),
        enabled: !!dataset.slug,
    });
    const topics = fetchedTopics ?? initialTopics;

    // Filtered subset (numeric/categorical fields that actually carry values)
    // for the Color By dropdown.
    const baseColorByMetadata = useMemo(
        () =>
            (metadata ?? []).filter(
                (f: any) =>
                    (f.is_numeric || f.is_categorical) && fieldValueCount(f) > 0
            ),
        [metadata]
    );

    // Concept cosine-similarity fields appear in the Color By dropdown as
    // synthetic continuous metadata fields. Only ready concepts show up; the
    // values are populated lazily (on toggle / dropdown selection) by the
    // latent store.
    const latentSimilarityData = useLatentManipulationStore((s) => s.similarityData);
    const latentAvailableConcepts = useLatentManipulationStore((s) => s.availableConcepts);
    const colorByMetadata = useMemo(() => {
        const base = Array.isArray(baseColorByMetadata) ? baseColorByMetadata : [];
        const synthetics: any[] = [];
        for (const concept of latentAvailableConcepts) {
            if (concept.status !== 'ready') continue;
            const field = latentSimilarityData.get(concept.id);
            // Synthetic field always advertised; values may be empty until
            // the user activates it (lazy load).
            synthetics.push({
                name: field?.name ?? `Cosine: ${concept.name}`,
                is_numeric: true,
                is_categorical: false,
                values: field?.values ?? [],
                _conceptCosine: true,
                _conceptId: concept.id,
            });
        }
        return [...base, ...synthetics];
    }, [baseColorByMetadata, latentAvailableConcepts, latentSimilarityData]);

    // Lazy-load similarity values when the user picks a "Cosine: …" field
    // straight from the Color By dropdown without going through the toggle.
    const colorByFieldFromConfig = useVisualizationConfigStore((s) => s.colorByField);
    useEffect(() => {
        if (!colorByFieldFromConfig?.startsWith('Cosine: ')) return;
        const field = colorByMetadata.find(
            (f: any) => f._conceptCosine && f.name === colorByFieldFromConfig
        );
        if (!field || (field.values && field.values.length > 0)) return;
        // Found a cosine field selected with no values yet → load it.
        useLatentManipulationStore
            .getState()
            .loadSimilarity(field._conceptId, dataset.id);
    }, [colorByFieldFromConfig, colorByMetadata, dataset.id]);

    // ADR-079: likewise the owner's default colouring. A metadata column
    // needs its type from the field list, so this re-runs as the list
    // settles; the store ignores a default once the viewer has chosen.
    const defaultColorBySetting = dataset.settings?.default_color_by ?? null;
    useEffect(() => {
        const choice = resolveDefaultColorBy(
            defaultColorBySetting,
            colorByMetadata,
            metadataLoading
        );
        if (!choice) return;
        useVisualizationConfigStore
            .getState()
            .applyDefaultColorBy(choice.field, choice.type, dataset.id);
    }, [dataset.id, defaultColorBySetting, colorByMetadata, metadataLoading]);

    // Synthesize overview points from bounds into minimal Data objects so the
    // canvas shows the full point cloud at first paint before streaming
    // completes. Flagged `placeholder` so the colour path draws them in the
    // loading colour rather than black, and stamped with their cluster record
    // (bounds.overview_clusters, when the server sends one) so they take the
    // real cluster colour as soon as the colour map knows that category.
    const overviewData = useMemo<Data[]>(() => {
        const ov = bounds?.overview ?? [];
        const clusters = bounds?.overview_clusters ?? [];
        return ov.map((p) => {
            const [id, x, y, c] = p;
            // c is absent on a stale server and null past the server's
            // record cap; either way the point has no cluster record.
            const rec = typeof c === 'number' ? clusters[c] : undefined;
            return {
                id,
                object_id: id,
                x,
                y,
                group: '',
                title: '',
                date: '',
                dataset_id: dataset.id,
                reducer_id: 0,
                sisters: 0,
                placeholder: true,
                cluster_topic: rec?.cluster_topic ?? undefined,
                cluster: rec?.cluster ?? undefined,
                hdbscan_cluster: rec?.hdbscan_cluster ?? undefined,
                kmeans_cluster_topic: rec?.kmeans_cluster_topic ?? undefined,
                hdbscan_cluster_topic: rec?.hdbscan_cluster_topic ?? undefined,
            } as Data;
        });
    }, [bounds, dataset.id]);

    const renderData = useMemo(
        () => mergeOverview(dataPoints, overviewData),
        [dataPoints, overviewData]
    );

    // Color maps
    const { colorMap, datasetColorMap, hybridColorMap, datasetBaseColors, datasetHues, metadataValueMap, metadataColorMap, continuousRange, sizeByData } = useColorMaps(colorSchemes, colorByMetadata);

    // DTW trajectory-alignment columns (written by
    // `make backfill-trajectory-alignment`): per-object normalized step
    // within its trajectory and deviation from the success spine. Consumed
    // by the sisters view's "Aligned" geometry; empty maps when the
    // dataset hasn't been backfilled (the layout falls back to
    // index-spaced flat lanes).
    const trajAlignment = useMemo(() => {
        const stepByObjectId = new Map<number, number>();
        const deviationByObjectId = new Map<number, number>();
        const fields = Array.isArray(baseColorByMetadata) ? baseColorByMetadata : [];
        for (const field of fields) {
            if (field?.name !== 'traj_step' && field?.name !== 'traj_deviation') continue;
            const target = field.name === 'traj_step' ? stepByObjectId : deviationByObjectId;
            for (const entry of field.values ?? []) {
                const v = Number(entry.value);
                if (entry.object_id !== undefined && Number.isFinite(v)) {
                    target.set(entry.object_id, v);
                }
            }
        }
        return { stepByObjectId, deviationByObjectId };
    }, [baseColorByMetadata]);

    // Initialize visualization data store
    useEffect(() => {
        const initialMaxDate =
            getMinMaxYears(initialDataPoints)?.max ?? Infinity;
        initializeData(initialDataPoints, initialMaxDate);
    }, [initializeData, initialDataPoints]);

    const throttledDataPoints = useThrottledValue(
        dataPoints,
        isStreaming ? 1000 : 0
    );
    useEffect(() => {
        // Use dataPoints (from store) not initialDataPoints (from server props)
        // so that after a live folder refresh, the timeline range covers new data
        initializeTimeline(throttledDataPoints);
        initializeClusterListFromData(throttledDataPoints);
    }, [
        initializeTimeline,
        initializeClusterListFromData,
        throttledDataPoints,
        // ADR-075: re-size the slider when the timeline field changes.
        timelineFieldData,
    ]);

    // Set up API dependency injection for topic management store
    useEffect(() => {
        setUpdateFunctions(updateClusterList, updateKMeans);
    }, [setUpdateFunctions, updateClusterList, updateKMeans]);

    if (kioskMode === 'chat') {
        return (
            <main className={styles.main}>
                <Qa
                    dataset={dataset}
                    fullscreen
                    chatOnly
                    onTelemetryEvent={emitTelemetryEvent}
                />
                {needsDecision && <TelemetryConsent onChoose={chooseConsent} />}
            </main>
        );
    }

    // The progressive stream died before delivering anything — surface the
    // failure with an actionable message instead of leaving the loading
    // modal spinning forever. A mid-stream failure (some chunks already
    // rendered) keeps the partial map; only the nothing-loaded case blocks.
    if (streamError && dataPoints.length === 0) {
        return (
            <main
                style={{
                    display: 'flex',
                    height: '100vh',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: '1rem',
                    padding: '2rem',
                    textAlign: 'center',
                }}
            >
                <p>Failed to load this dataset.</p>
                <pre
                    style={{
                        maxWidth: '80ch',
                        whiteSpace: 'pre-wrap',
                        wordBreak: 'break-word',
                        opacity: 0.7,
                        fontSize: '0.85rem',
                    }}
                >
                    {streamError}
                </pre>
                <button onClick={retryStream}>Retry</button>
            </main>
        );
    }

    // Algorithmic Mirror (ADR-074): the map HUD replaces the engine chrome
    // (mirror-design/mirror-map.html); the replaced parts stay mounted in
    // MirrorEngineSlot. Other brands render them as before.
    const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';
    const engineChrome = (panel: Parameters<typeof MirrorEngineSlot>[0]['panel'], node: React.ReactNode) =>
        IS_MIRROR ? <MirrorEngineSlot panel={panel}>{node}</MirrorEngineSlot> : node;

    return (
        <main className={styles.main}>
            {isMobileLandscape && !IS_MIRROR ? (
                <MobileToolbar datasetName={dataset.name} metadata={metadata} />
            ) : (
                <Toolbar
                    datasetName={dataset.name}
                    metadata={metadata}
                />
            )}
            {engineChrome('topbar', <TopNav
                selectedDataset={dataset}
                allDatasets={datasets || []}
                selectedDatasets={selectedDatasets}
                setSelectedDatasets={setSelectedDatasets}
                addDatasets={addDatasets}
                loadingNewDatasets={isAddingDatasets}
                syncStatus={syncStatus}
                processingProgress={processingProgress}
                streamTotal={bounds?.total ?? 0}
                isStreaming={isStreaming}
            />)}
            {isMobileLandscape && (
                <MobileSelection
                    sidebarObject={sidebarObject}
                    colorMap={colorMap}
                    datasetColorMap={datasetColorMap}
                    groupByDataset={isMultiDataset}
                    allDatasets={datasets || []}
                    topOffset={58}
                    onClose={() => {
                        setSidebarObject(undefined);
                        setSelectionPanelOpen(false);
                    }}
                />
            )}
            {loadingModalOpen && (
                <Loading
                    loaded={visualizationLoaded}
                    setLoadingModalOpen={setLoadingModalOpen}
                />
            )}
            <Visualization
                dataset={dataset}
                className={styles.scatter_area}
                data={renderData}
                topics={topics}
                visualizationLoaded={visualizationLoaded}
                sidebarObject={sidebarObject}
                // `??`, not `||`: a numeric field whose max is 0 is a
                // real bound; unmapped points must land on it, not at ∞.
                maxDate={minMaxYears?.max ?? Infinity}
                timelineMode={timelineMode}
                timelineValueMap={timelineValueMap}
                colorMap={colorMap}
                datasetColorMap={datasetColorMap}
                hybridColorMap={hybridColorMap}
                setVisualizationLoaded={setVisualizationLoaded}
                setSidebarObject={handleSetSidebarObject}
                groupByDataset={isMultiDataset}
                keepSearch={keepSearch}
                targetDatasetId={targetDatasetId}
                colorSchemes={colorSchemes}
                metadataValueMap={metadataValueMap}
                metadataColorMap={metadataColorMap}
                sizeByData={sizeByData}
                atlasVersion={atlasVersion}
                initialBounds={bounds}
                isStreaming={isStreaming}
                trajAlignment={trajAlignment}
            />

            <SelectionPanel
                sidebarObject={sidebarObject}
                colorMap={colorMap}
                datasetColorMap={datasetColorMap}
                groupByDataset={isMultiDataset}
                selectedDataset={dataset}
                allDatasets={datasets || []}
            />
            {/* Algorithmic Mirror (ADR-074): the map HUD */}
            {IS_MIRROR && <MirrorMapHud dataset={dataset} />}
            <Sidebar
                setSidebarObject={setSidebarObject}
                sidebarObject={sidebarObject}
                colorMap={colorMap}
                datasetColorMap={datasetColorMap}
                groupByDataset={isMultiDataset}
                selectedDataset={dataset}
                generationRecipe={generationRecipe}
                setGenerationRecipe={setGenerationRecipe}
                considerationDict={considerationDict}
                setConsiderationDict={setConsiderationDict}
            />
            <Settings
                dataset={dataset}
                data={dataPoints}
                setData={setDataPoints}
                colorSchemes={colorSchemes}
                metadata={colorByMetadata}
                topics={topics}
            />
            <ProjectionTransform
                dataset={dataset}
                data={dataPoints}
                setData={setDataPoints}
            />
            {/* The panel's built-in field stats and the filter pass are
                O(n) over the whole array; feed it the ~1/s throttled view
                while streaming (identical to dataPoints once complete). */}
            <MetadataFilters data={throttledDataPoints} dataset={dataset} />
            <ComparativeDatasetPanel
                selectedDataset={dataset}
                allDatasets={datasets || []}
                addDatasets={addDatasets}
                loadingNewDatasets={isAddingDatasets}
                selectedDatasets={selectedDatasets}
                setSelectedDatasets={setSelectedDatasets}
            />
            <Qa
                dataset={dataset}
                onTelemetryEvent={kioskActive ? emitTelemetryEvent : undefined}
                onCitationClick={handleCitationClick}
                onTopicClick={handleTopicClick}
            />
            {engineChrome('search', <Search dataset={dataset} />)}
            {engineChrome('summary', <SummaryMap dataInView={dataInView} dataset={dataset} />)}
            {engineChrome('timeline', <BottomNav
                maxRange={minMaxYears}
                dataset={dataset}
                metadata={metadata}
                metadataLoading={metadataLoading}
                dataPoints={throttledDataPoints}
            />)}
            {listViewSelected && (
                <ListView
                    data={dataPoints}
                    datasetId={dataset.id}
                    setSidebarObject={handleSetSidebarObject}
                    metadata={metadata}
                />
            )}
            {engineChrome('legend', <Legend
                groupByDataset={isMultiDataset}
                allDatasets={datasets || []}
                colorSchemes={colorSchemes}
                metadata={colorByMetadata}
                continuousRange={continuousRange}
                sizeByData={sizeByData}
                clusterLabels={clusterLabels}
            />)}
            {needsDecision && <TelemetryConsent onChoose={chooseConsent} />}
        </main>
    );
}

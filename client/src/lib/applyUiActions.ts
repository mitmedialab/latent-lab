import { UiAction } from '@/types/QaSearchResult';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import SearchResult from '@/types/SearchResult';
import { AutoplayScale } from '@/types/AutoplayScale';
import { useTimelineStore } from '@/stores/useTimelineStore';
import {
    useVisualizationConfigStore,
    ColorByFieldType,
    ClusteringViewMethod,
    ConvergenceMode,
} from '@/stores/useVisualizationConfigStore';
import {
    useMetadataFiltersStore,
    MetadataFilter,
} from '@/stores/useMetadataFiltersStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useSemanticAxesStore } from '@/stores/useSemanticAxesStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import {
    useAgentActionsStore,
    AgentViewSnapshot,
} from '@/stores/useAgentActionsStore';
import { setAttributeTrigger } from '@/stores/useKioskTelemetryStore';
import { DisplayModeOptions } from '@/components/Settings/types/DisplayMode';
import { getSearchEmbedding } from '@/components/Search/utils';
import {
    changeAxes,
    fetchTimeSeriesData,
} from '@/components/SemanticAxes/utils';
import { getTimelineWindowForIds } from '@/utils/timeline';

// Bring the map back to a clean "on-load" baseline before the agent layers a
// new transformation on top, so each agent-driven view starts from a known
// state instead of inheriting the previous turn's overrides (ADR-062 follow-up).
// Deliberately NARROW: it only undoes view augmentations the agent itself may
// have applied — thumbnails (force-on), size-by, and the timeline window /
// autoplay. It intentionally leaves the user's own controls alone: color-by,
// snap-to-grid, metadata filters, and point/topic selections are preserved.
// Caller gates this on kiosk=full + the presence of explicit ui_actions.
export function resetMapToNeutral(): void {
    const timeline = useTimelineStore.getState();
    timeline.stopAutoplay();
    timeline.updateTimelineToFullRange(); // timelineRange ← full minMaxYears

    const config = useVisualizationConfigStore.getState();
    config.setForceThumbnailsVisible(false);
    config.setSizeByField('none', null);
    // The Convergence Lens is agent-toggleable (show_convergence), so each
    // new question starts with it off — the agent re-enables it (and its
    // weighting) when the answer warrants.
    config.setConvergenceVisible(false);
    config.setConvergenceOpportunityMode(false);
}

// Milliseconds per autoplay step for each timeline scale — mirrors
// BottomNav's getAutoplayScale so an agent-started sweep advances exactly
// like the user pressing Play.
const AUTOPLAY_STEP_MS: Record<AutoplayScale, number> = {
    [AutoplayScale.Year]: 31557600000,
    [AutoplayScale.Month]: 2629800000,
    [AutoplayScale.Week]: 604800000,
    [AutoplayScale.Day]: 86400000,
    [AutoplayScale.Hour]: 3600000,
    [AutoplayScale.Minute]: 60000,
    [AutoplayScale.Second]: 1000,
};
const AUTOPLAY_INTERVAL_MS = 500; // matches BottomNav's toggleAutoplay

// Tag a synchronous run of store mutations as chat-agent-driven so the
// map.attribute_changed telemetry subscriber records trigger "chat_agent".
// Zustand fires subscribers synchronously inside set(), so the marker only
// needs to span the synchronous call — never hold it across an await, or a
// concurrent user click would be mis-attributed.
function withAgentTrigger(fn: () => void): void {
    setAttributeTrigger('chat_agent');
    try {
        fn();
    } finally {
        setAttributeTrigger('user');
    }
}

// How long the metadata-filter action waits for the MetadataFilters
// component to load per-object field values before giving up.
const METADATA_FIELDS_TIMEOUT_MS = 10000;

// Delay before a navigate_to_dataset directive is honoured, so the agent's
// answer paints and is readable before the page changes — and so Undo within
// the window cancels the navigation (the generation bump drops it).
const NAVIGATE_DELAY_MS = 1500;

// Capture every view-state slice agent actions can touch, for snapshot-based
// Undo. References (Maps/Sets/arrays) are stored as-is: all stores replace
// rather than mutate these containers, so the captured references stay
// pristine.
export function captureViewSnapshot(): AgentViewSnapshot {
    const timeline = useTimelineStore.getState();
    const config = useVisualizationConfigStore.getState();
    const meta = useMetadataFiltersStore.getState();
    const selection = useVisualizationSelectionStore.getState();
    const searchQA = useSearchQAStore.getState();
    const axes = useSemanticAxesStore.getState();
    const data = useVisualizationDataStore.getState();
    const panels = useUIPanelStore.getState();
    return {
        timelineRange: timeline.timelineRange,
        config: {
            displayMode: config.displayMode,
            clusteringViewMethod: config.clusteringViewMethod,
            useClusterTopic: config.useClusterTopic,
            useClustering: config.useClustering,
            colorByField: config.colorByField,
            colorByFieldType: config.colorByFieldType,
            colorRangeOverride: config.colorRangeOverride,
            legendZOrder: config.legendZOrder,
            sizeByField: config.sizeByField,
            sizeByFieldType: config.sizeByFieldType,
            forceThumbnailsVisible: config.forceThumbnailsVisible,
            convergenceVisible: config.convergenceVisible,
            convergenceMode: config.convergenceMode,
            convergenceOpportunityMode: config.convergenceOpportunityMode,
        },
        filters: meta.filters,
        filteredObjectIds: meta.filteredObjectIds,
        selectedObjectIds: selection.selectedObjectIds,
        searchResult: searchQA.searchResult,
        keywordMatchIds: searchQA.keywordMatchIds,
        semanticAxes: {
            active: axes.semanticAxesActive,
            xAxis: axes.xAxis,
            yAxis: axes.yAxis,
            originalData: axes.originalData,
        },
        dataPoints: data.dataPoints,
        panels: {
            settingsSelected: panels.settingsSelected,
            listViewSelected: panels.listViewSelected,
            workbenchOpen: panels.workbenchOpen,
            comparativeDatasetPanelOpen: panels.comparativeDatasetPanelOpen,
            metadataFiltersPanelOpen: panels.metadataFiltersPanelOpen,
            projectionTransformPanelOpen: panels.projectionTransformPanelOpen,
        },
    };
}

// Restore a snapshot captured by captureViewSnapshot. Store slices are
// written back directly (setState) rather than through the interactive
// setters, whose side effects (e.g. setColorByField clearing
// colorRangeOverride) would fight the restore.
export function restoreViewSnapshot(snap: AgentViewSnapshot): void {
    setAttributeTrigger('chat_agent');
    try {
        const timeline = useTimelineStore.getState();
        timeline.stopAutoplay();
        timeline.setTimelineRange(snap.timelineRange);

        useVisualizationConfigStore.setState({ ...snap.config });

        useMetadataFiltersStore.setState({
            filters: snap.filters,
            filteredObjectIds: snap.filteredObjectIds,
        });

        useVisualizationSelectionStore
            .getState()
            .setSelectedObjectIds(snap.selectedObjectIds);

        useSearchQAStore.getState().setSearchResult(snap.searchResult);
        useSearchQAStore.getState().setKeywordMatchIds(snap.keywordMatchIds);

        // Coordinates: only restore when the agent changed the projection
        // (semantic axes toggled or re-phrased). Restoring unconditionally
        // could revert an unrelated data refresh that landed in between.
        const axesNow = useSemanticAxesStore.getState();
        const axesChanged =
            axesNow.semanticAxesActive !== snap.semanticAxes.active ||
            axesNow.xAxis !== snap.semanticAxes.xAxis ||
            axesNow.yAxis !== snap.semanticAxes.yAxis;
        if (axesChanged) {
            useVisualizationDataStore.getState().setDataPoints(snap.dataPoints);
            useSemanticAxesStore.setState({
                semanticAxesActive: snap.semanticAxes.active,
                xAxis: snap.semanticAxes.xAxis,
                yAxis: snap.semanticAxes.yAxis,
                isSemanticAxesSubmitting: false,
                originalData: snap.semanticAxes.originalData,
            });
        }

        // Panel flags the open_panel directive may have flipped. qaSelected
        // is never in the snapshot: restoring it could close the chat the
        // user is pressing Undo in.
        if (snap.panels) {
            useUIPanelStore.setState({ ...snap.panels });
        }
    } finally {
        setAttributeTrigger('user');
    }
}

// Explicit Undo for the latest agent action batch (the button under the chat
// answer). Restores the pre-batch snapshot and invalidates any in-flight
// async action steps.
export function undoAgentActions(): void {
    const store = useAgentActionsStore.getState();
    const snap = store.snapshot;
    if (!snap || store.undone) return;
    store.markUndone(); // bumps generation first → async steps drop out
    restoreViewSnapshot(snap);
}

// Wait until the MetadataFilters component has loaded per-object field
// values (it fetches them lazily). Returns false on timeout.
async function waitForMetadataFields(): Promise<boolean> {
    const store = useMetadataFiltersStore;
    if (store.getState().fieldsLoaded) return true;
    store.getState().requestFields();
    return new Promise<boolean>((resolve) => {
        const timer = setTimeout(() => {
            unsub();
            resolve(store.getState().fieldsLoaded);
        }, METADATA_FIELDS_TIMEOUT_MS);
        const unsub = store.subscribe((state) => {
            if (state.fieldsLoaded) {
                clearTimeout(timer);
                unsub();
                resolve(true);
            }
        });
    });
}

// Deactivate semantic axes and restore the pre-projection coordinates.
// Mirrors the panel's Reset button (minus its local input state).
function resetSemanticAxesWithData(): void {
    const axes = useSemanticAxesStore.getState();
    if (!axes.semanticAxesActive && !axes.originalData) return;
    const data = useVisualizationDataStore.getState();
    const original = axes.originalData ?? data.initialDataPoints;
    if (original && original.length > 0) {
        data.setDataPoints(original.map((d) => ({ ...d })));
    }
    axes.resetSemanticAxes(); // clears flags + originalData
    useTimelineStore.getState().setTimeWindow('years');
}

interface ApplyContext {
    dataset: Dataset;
    // The answer's highlighted object ids — used to position a
    // set_timeline_range window from the cited points' own client-side dates.
    topObjectIds?: number[];
    // Batch generation for async invalidation.
    generation: number;
    // True in kiosk sessions (?kiosk=…), where most Toolbar panels are
    // disabled — panel/navigation directives are suppressed to match.
    kioskLocked?: boolean;
    // Router push to another dataset's map ('/' + slug), injected by the
    // calling component (this module can't call useRouter itself).
    navigate?: (slug: string) => void;
}

function stillCurrent(generation: number): boolean {
    return useAgentActionsStore.getState().isCurrent(generation);
}

// Apply the agent's declarative view-control directives to the map
// (ADR-062 / ADR-065, docs/spec-agentic-ui-actions.md). Directives are
// validated server-side against the dataset's real capabilities, so this
// maps each type to the canonical store setter — exactly what the user
// clicking the corresponding control would do. Unknown types are ignored.
// Async because some directives reproduce a manual flow that includes a
// fetch (semantic search projection, semantic axes re-projection); those
// steps re-check the batch generation after each await so an Undo or a
// newer batch cancels them.
export async function applyUiActions(
    actions: UiAction[] | undefined,
    ctx: ApplyContext,
    opts?: { timelineWindowOverride?: { min: number; max: number } }
): Promise<void> {
    if (!actions || actions.length === 0) return;

    for (const action of actions) {
        if (!stillCurrent(ctx.generation)) return;
        switch (action.type) {
            case 'set_timeline_range': {
                // Prefer a window derived from the cited points' own client-side
                // dates (passed by the caller) over the agent's absolute epoch-ms,
                // which is in the server's Object.date space and can land the
                // window at the wrong end of the client's timeline. Fall back to
                // the agent's values when no cited points resolve.
                const override = opts?.timelineWindowOverride;
                let start = override ? override.min : action.start;
                let end = override ? override.max : action.end;
                if (
                    typeof start === 'number' &&
                    typeof end === 'number'
                ) {
                    if (end < start) {
                        [start, end] = [end, start];
                    }
                    // Clamp the agent's window into the client's ACTUAL data
                    // range (minMaxYears). The agent computes start/end from the
                    // server's live max Object.date, which can sit beyond the
                    // client's loaded map snapshot — e.g. a live folder whose
                    // newest items aren't in the reduced data yet. Left
                    // unclamped, the slider handles render past 100% (off-screen,
                    // so they "disappear") and the deck.gl date filter matches no
                    // points (the map goes blank). Clamping keeps the window
                    // over real data; widening a razor-thin window keeps the two
                    // handles distinct and points in/near it visible.
                    const { minMaxYears } = useTimelineStore.getState();
                    if (minMaxYears) {
                        const { min, max } = minMaxYears;
                        start = Math.min(Math.max(start, min), max);
                        end = Math.min(Math.max(end, min), max);
                        const fullSpan = Math.max(max - min, 0);
                        const minSpan = fullSpan > 0 ? fullSpan * 0.02 : 0;
                        if (end - start < minSpan) {
                            const padHalf = (minSpan - (end - start)) / 2;
                            start = Math.max(min, start - padHalf);
                            end = Math.min(max, end + padHalf);
                        }
                    }
                    useTimelineStore
                        .getState()
                        .setTimelineRange({ min: start, max: end });
                }
                break;
            }
            case 'set_color_by': {
                if (action.field) {
                    withAgentTrigger(() =>
                        useVisualizationConfigStore
                            .getState()
                            .setColorByField(
                                action.field as string,
                                (action.field_type ?? null) as ColorByFieldType
                            )
                    );
                }
                break;
            }
            case 'set_size_by': {
                if (action.field) {
                    withAgentTrigger(() =>
                        useVisualizationConfigStore
                            .getState()
                            .setSizeByField(
                                action.field as string,
                                (action.field_type ?? null) as ColorByFieldType
                            )
                    );
                }
                break;
            }
            case 'semantic_search': {
                // Reproduce the search bar's flow exactly: same authenticated
                // GET /dataset/{id}/search, same store write, same camera
                // fly-to + spotlight animation in Visualization. The search
                // projection is in the default (UMAP) space, so if semantic
                // axes are active, reset them first — the same order the UI
                // enforces on the user ("Reset Semantic Axes to Search").
                if (!action.query) break;
                if (useSemanticAxesStore.getState().semanticAxesActive) {
                    resetSemanticAxesWithData();
                    useVisualizationConfigStore
                        .getState()
                        .setDisplayMode(DisplayModeOptions.TOPOLOGICAL_MAP);
                }
                await getSearchEmbedding(
                    ctx.dataset,
                    action.query,
                    (result: SearchResult) => {
                        if (stillCurrent(ctx.generation)) {
                            useSearchQAStore.getState().setSearchResult(result);
                        }
                    },
                    () => {}
                );
                break;
            }
            case 'keyword_matches': {
                if (action.object_ids && action.object_ids.length > 0) {
                    useSearchQAStore
                        .getState()
                        .setKeywordMatchIds(action.object_ids);
                }
                break;
            }
            case 'set_metadata_filter': {
                if (!action.field || !action.filter_kind) break;
                const ready = await waitForMetadataFields();
                if (!ready || !stillCurrent(ctx.generation)) break;
                const metaStore = useMetadataFiltersStore.getState();
                const existing = metaStore.filters.get(action.field);
                let filter: MetadataFilter | null = null;
                if (action.filter_kind === 'numeric') {
                    // Prefer the client's own data extents when the panel has
                    // already initialized this field — they're computed from
                    // the full loaded data rather than the server's sample.
                    const dataMin =
                        existing?.type === 'numeric'
                            ? existing.dataMin
                            : action.data_min ?? action.min ?? 0;
                    const dataMax =
                        existing?.type === 'numeric'
                            ? existing.dataMax
                            : action.data_max ?? action.max ?? 0;
                    const lo = Math.max(action.min ?? dataMin, dataMin);
                    const hi = Math.min(action.max ?? dataMax, dataMax);
                    filter = {
                        type: 'numeric',
                        field:
                            existing?.field ??
                            action.field.replace(/_/g, ' '),
                        min: Math.min(lo, hi),
                        max: Math.max(lo, hi),
                        dataMin,
                        dataMax,
                        enabled: true,
                    };
                } else if (
                    action.filter_kind === 'categorical' &&
                    action.values &&
                    action.values.length > 0
                ) {
                    const baseValues =
                        existing?.type === 'categorical'
                            ? existing.allValues
                            : action.all_values ?? action.values;
                    // Canonicalize the kept values against the client's own
                    // value list (case-insensitive) so Set membership checks
                    // in the filter recompute match exactly. Values with no
                    // client-side counterpart are kept verbatim: they are
                    // server-validated STORED values that may simply sit past
                    // the client list's cap or postdate its fetch.
                    const canonical = new Map(
                        baseValues.map((v) => [v.trim().toLowerCase(), v])
                    );
                    const kept = new Set<string>();
                    for (const v of action.values) {
                        const hit = canonical.get(v.trim().toLowerCase());
                        kept.add(hit !== undefined ? hit : v);
                    }
                    if (kept.size === 0) break;
                    // Union so the "is narrowing" checks (selectedValues.size
                    // < allValues.length) stay meaningful for verbatim keeps.
                    const allValues = Array.from(
                        new Set([...baseValues, ...Array.from(kept)])
                    );
                    filter = {
                        type: 'categorical',
                        field:
                            existing?.field ??
                            action.field.replace(/_/g, ' '),
                        selectedValues: kept,
                        allValues,
                        enabled: true,
                    };
                }
                if (filter) {
                    metaStore.setFilter(action.field, filter);
                }
                break;
            }
            case 'clear_metadata_filters': {
                // Mirror the panel's "Clear All Filters": widen every filter
                // back to its full range / all values and disable it, then
                // drop the computed id set.
                const metaStore = useMetadataFiltersStore.getState();
                metaStore.filters.forEach((filter, key) => {
                    if (filter.type === 'numeric') {
                        metaStore.setFilter(key, {
                            ...filter,
                            min: filter.dataMin,
                            max: filter.dataMax,
                            enabled: false,
                        });
                    } else {
                        metaStore.setFilter(key, {
                            ...filter,
                            selectedValues: new Set(filter.allValues),
                            enabled: false,
                        });
                    }
                });
                metaStore.setFilteredObjectIds(null);
                break;
            }
            case 'highlight_topic': {
                if (!action.object_ids || action.object_ids.length === 0) {
                    break;
                }
                // The cited-docs QA highlight takes priority over topic
                // selection in the map's getFillColor, so clear it first —
                // identical to the manual topic-chip click path.
                useSearchQAStore.getState().resetQaResults();
                useVisualizationSelectionStore
                    .getState()
                    .setSelectedObjectIds(new Set(action.object_ids));
                break;
            }
            case 'focus_object': {
                if (typeof action.object_id === 'number') {
                    // One-shot request consumed by Visualization — the same
                    // camera fly-to + Selection panel as clicking the point.
                    useSearchQAStore
                        .getState()
                        .setFocusObjectId(action.object_id);
                }
                break;
            }
            case 'play_timeline': {
                const timeline = useTimelineStore.getState();
                const { minMaxYears, timelineMode, timelineAutoplayStep } =
                    timeline;
                if (!minMaxYears) break;
                let start =
                    typeof action.start === 'number'
                        ? action.start
                        : minMaxYears.min;
                let end =
                    typeof action.end === 'number'
                        ? action.end
                        : minMaxYears.max;
                if (end < start) [start, end] = [end, start];
                start = Math.min(Math.max(start, minMaxYears.min), minMaxYears.max);
                end = Math.min(Math.max(end, minMaxYears.min), minMaxYears.max);
                if (end <= start) break;
                const sweep = { min: start, max: end };
                // Same mechanics as the user pressing Play in BottomNav:
                // start from the window's left edge and advance one scale
                // step every tick, wrapping at the end.
                const scale = timeline.calculateAutoplayScale(sweep);
                timeline.setAutoplayScale(scale);
                timeline.setTimelineRange({ min: start, max: start });
                // Date axes advance one scale unit; numeric metadata axes
                // use the field's own per-tick step (ADR-075); id mode
                // steps one row.
                const step =
                    timelineMode === 'date'
                        ? AUTOPLAY_STEP_MS[scale]
                        : timelineMode === 'numeric'
                          ? timelineAutoplayStep
                          : 1;
                timeline.startAutoplay(AUTOPLAY_INTERVAL_MS, step, sweep);
                break;
            }
            case 'set_semantic_axes': {
                const axes = useSemanticAxesStore.getState();
                if (axes.isSemanticAxesSubmitting) break;
                const x = (action.x_axis ?? '').trim();
                const y = (action.y_axis ?? '').trim();
                if (!x && !y) break;
                const dataStore = useVisualizationDataStore.getState();
                // First projection captures the pre-projection coordinates —
                // shared with the panel so its Reset button restores them. If
                // the projection fetch fails below and axes weren't already
                // active, drop the speculative capture again.
                const hadSnapshot = axes.originalData !== null;
                axes.captureOriginalData(dataStore.dataPoints);
                const dropSnapshotOnFailure = () => {
                    if (!hadSnapshot) {
                        useSemanticAxesStore.getState().clearOriginalData();
                    }
                };
                axes.setIsSemanticAxesSubmitting(true);
                try {
                    if (x.toLowerCase() === 'time') {
                        const timeWindow =
                            useTimelineStore.getState().timeWindow;
                        const newData = await fetchTimeSeriesData(
                            ctx.dataset,
                            y,
                            timeWindow
                        );
                        if (
                            newData.length === 0 ||
                            !stillCurrent(ctx.generation)
                        ) {
                            dropSnapshotOnFailure();
                            break;
                        }
                        useSemanticAxesStore.getState().setTimeAxis(y);
                        useVisualizationDataStore
                            .getState()
                            .setDataPoints(newData);
                    } else {
                        const xAxis = x || y;
                        const yAxis = y || x;
                        const current =
                            useVisualizationDataStore.getState().dataPoints;
                        const newData = await changeAxes(
                            ctx.dataset,
                            xAxis,
                            yAxis,
                            current
                        );
                        if (
                            newData.length === 0 ||
                            !stillCurrent(ctx.generation)
                        ) {
                            dropSnapshotOnFailure();
                            break;
                        }
                        const byId = new Map(
                            newData.map((nd) => [nd.object_id, nd])
                        );
                        const merged = current.map((d: Data) => {
                            const match = byId.get(d.object_id);
                            return match
                                ? { ...d, x: match.x, y: match.y }
                                : d;
                        });
                        useSemanticAxesStore
                            .getState()
                            .activateSemanticAxes(xAxis, yAxis);
                        useVisualizationDataStore
                            .getState()
                            .setDataPoints(merged);
                    }
                    // Mirror the manual flow's ProjectionTransform Apply:
                    // Semantic Axes display mode, clustering overlays off.
                    withAgentTrigger(() => {
                        const config = useVisualizationConfigStore.getState();
                        config.setDisplayMode(DisplayModeOptions.SEMANTIC_AXES);
                        config.setUseClusterTopic(false);
                        config.setUseClustering(false);
                    });
                } finally {
                    useSemanticAxesStore
                        .getState()
                        .setIsSemanticAxesSubmitting(false);
                }
                break;
            }
            case 'set_clustering_view': {
                if (action.method) {
                    useVisualizationConfigStore
                        .getState()
                        .setClusteringViewMethod(
                            action.method as ClusteringViewMethod
                        );
                }
                break;
            }
            case 'show_convergence': {
                // Switch on the Convergence Lens heatmap (find_convergence
                // tool). The layer itself only renders when exactly two
                // datasets are displayed; useConvergence fetches the field.
                withAgentTrigger(() => {
                    const config = useVisualizationConfigStore.getState();
                    if (
                        action.mode === 'convergence' ||
                        action.mode === 'density' ||
                        action.mode === 'gap'
                    ) {
                        config.setConvergenceMode(
                            action.mode as ConvergenceMode
                        );
                    }
                    // Mirror the agent's value/readiness weighting on the
                    // client's heatmap fetch via the server-side preset
                    // (fields are detected there; missing ones degrade).
                    if (action.weight_by) {
                        config.setConvergenceOpportunityMode(
                            action.weight_by !== 'none'
                        );
                    }
                    config.setConvergenceVisible(true);
                });
                break;
            }
            case 'reset_view': {
                // Back to the on-load default view. Touches only the slices
                // agent actions can change; palette/snap-to-grid and other
                // purely-user preferences are left alone.
                const timeline = useTimelineStore.getState();
                timeline.stopAutoplay();
                timeline.updateTimelineToFullRange();
                resetSemanticAxesWithData();
                withAgentTrigger(() => {
                    const config = useVisualizationConfigStore.getState();
                    config.setDisplayMode(DisplayModeOptions.TOPOLOGICAL_MAP);
                    config.setColorByField('cluster', null);
                    config.setSizeByField('none', null);
                    config.setForceThumbnailsVisible(false);
                    config.setConvergenceVisible(false);
                    // Re-derive the clustering overlay booleans from the
                    // current method (semantic axes / manual toggles may have
                    // zeroed them).
                    config.setClusteringViewMethod(config.clusteringViewMethod);
                });
                const metaStore = useMetadataFiltersStore.getState();
                metaStore.filters.forEach((filter, key) => {
                    if (filter.type === 'numeric') {
                        metaStore.setFilter(key, {
                            ...filter,
                            min: filter.dataMin,
                            max: filter.dataMax,
                            enabled: false,
                        });
                    } else {
                        metaStore.setFilter(key, {
                            ...filter,
                            selectedValues: new Set(filter.allValues),
                            enabled: false,
                        });
                    }
                });
                metaStore.setFilteredObjectIds(null);
                useVisualizationSelectionStore
                    .getState()
                    .setSelectedObjectIds(new Set());
                useSearchQAStore.getState().setSearchResult(undefined);
                useSearchQAStore.getState().setKeywordMatchIds(null);
                break;
            }
            case 'open_panel': {
                // Same open + mutual-exclusion the Toolbar buttons perform,
                // EXCEPT qaSelected is never touched: the agent lives inside
                // the Qa panel, and closing it (as the buttons do) would
                // hide the answer being delivered. Under a kiosk lockdown
                // (?kiosk=…) every panel button except Settings is disabled,
                // so the same panels are off-limits here.
                if (ctx.kioskLocked && action.panel !== 'settings') break;
                const panels = useUIPanelStore.getState();
                const closeOthers = (except: string) => {
                    if (except !== 'settings') panels.setSettingsSelected(false);
                    if (except !== 'workbench') panels.setWorkbenchOpen(false);
                    if (except !== 'comparative_dataset')
                        panels.setComparativeDatasetPanelOpen(false);
                    if (except !== 'metadata_filters')
                        panels.setMetadataFiltersPanelOpen(false);
                    if (except !== 'projection_transform')
                        panels.setProjectionTransformPanelOpen(false);
                };
                withAgentTrigger(() => {
                    switch (action.panel) {
                        case 'settings':
                            panels.setSettingsSelected(true);
                            closeOthers('settings');
                            break;
                        case 'metadata_filters':
                            panels.setMetadataFiltersPanelOpen(true);
                            closeOthers('metadata_filters');
                            break;
                        // List View coexists with the other panels (its
                        // Toolbar button closes nothing).
                        case 'list_view':
                            panels.setListViewSelected(true);
                            break;
                        case 'workbench':
                            panels.setWorkbenchOpen(true);
                            closeOthers('workbench');
                            break;
                        case 'comparative_dataset':
                            panels.setComparativeDatasetPanelOpen(true);
                            closeOthers('comparative_dataset');
                            break;
                        case 'projection_transform':
                            panels.setProjectionTransformPanelOpen(true);
                            closeOthers('projection_transform');
                            break;
                        default:
                            break;
                    }
                });
                break;
            }
            case 'navigate_to_dataset': {
                // Server-validated: the slug is a dataset the user may see.
                // Deferred so the answer paints before the page changes; the
                // generation re-check means Undo (or a newer batch) within
                // the window cancels the navigation. Non-undoable after
                // that: the map unmount drops the snapshot and chat state.
                if (ctx.kioskLocked) break;
                const { slug } = action;
                const navigate = ctx.navigate;
                if (!slug || !navigate) break;
                setTimeout(() => {
                    if (stillCurrent(ctx.generation)) navigate(slug);
                }, NAVIGATE_DELAY_MS);
                break;
            }
            default:
                break;
        }
    }
}

// Orchestrate one agent action batch end-to-end: snapshot the current view
// (for Undo), record the user-facing summary (the gray note under the chat
// answer), reset transient view augmentations, then apply the directives.
// This is the single entry point the Qa result flow calls (ADR-065).
export async function applyAgentActions(
    actions: UiAction[] | undefined,
    ctx: {
        dataset: Dataset;
        topObjectIds?: number[];
        kioskLocked?: boolean;
        navigate?: (slug: string) => void;
    }
): Promise<void> {
    if (!actions || actions.length === 0) return;

    const snapshot = captureViewSnapshot();
    const summary = actions
        .map((a) => a.rationale ?? a.type)
        .filter((s): s is string => Boolean(s));
    const generation = useAgentActionsStore
        .getState()
        .beginBatch(snapshot, summary);

    // Tag the synchronous map mutations as chat-agent-driven so the
    // map.attribute_changed telemetry subscriber records trigger "chat_agent".
    // Async continuations re-tag around their own store writes.
    setAttributeTrigger('chat_agent');
    let timelineWindowOverride: { min: number; max: number } | undefined;
    try {
        resetMapToNeutral();
        // Position any timeline filter from the cited points' OWN client-side
        // dates, so the window lands where those items actually sit on the
        // client's timeline — rather than trusting the agent's server-space
        // epoch-ms. Falls back to the agent's values when no cited points
        // resolve in the loaded data.
        const wantsTimeline = actions.some(
            (a) => a.type === 'set_timeline_range'
        );
        timelineWindowOverride = wantsTimeline
            ? getTimelineWindowForIds(
                  ctx.topObjectIds,
                  useVisualizationDataStore.getState().dataPoints,
                  useTimelineStore.getState().timelineMode,
                  useTimelineStore.getState().timelineValueMap
              )
            : undefined;
    } finally {
        setAttributeTrigger('user');
    }

    // Tracked store mutations inside the dispatcher tag themselves via
    // withAgentTrigger — the marker is never held across an await, so user
    // clicks that land while an async action step is in flight keep their
    // "user" attribution.
    await applyUiActions(
        actions,
        { ...ctx, generation },
        timelineWindowOverride ? { timelineWindowOverride } : undefined
    );
}

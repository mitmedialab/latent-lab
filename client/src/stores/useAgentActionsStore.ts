import { create } from 'zustand';
import Data from '@/types/Data';
import SearchResult from '@/types/SearchResult';
import Range from '@/types/Range';
import { MetadataFilter } from '@/stores/useMetadataFiltersStore';
import {
    ColorByFieldType,
    ClusteringViewMethod,
    ConvergenceMode,
} from '@/stores/useVisualizationConfigStore';
import { DisplayModeOptions } from '@/components/Settings/types/DisplayMode';

// Snapshot of every view-state slice the chat agent's UI actions can touch,
// captured immediately BEFORE a batch of agent actions is applied. Undo is a
// plain state restore of this snapshot — directives are declarative, so no
// inverse-op replay is needed (docs/spec-agentic-ui-actions.md, ADR-065).
export interface AgentViewSnapshot {
    timelineRange: Range | undefined;
    config: {
        displayMode: DisplayModeOptions;
        clusteringViewMethod: ClusteringViewMethod;
        useClusterTopic: boolean;
        useClustering: boolean;
        colorByField: string;
        colorByFieldType: ColorByFieldType;
        colorRangeOverride: { min: number; max: number } | null;
        legendZOrder: string[] | null;
        sizeByField: string;
        sizeByFieldType: ColorByFieldType;
        forceThumbnailsVisible: boolean;
        convergenceVisible: boolean;
        convergenceMode: ConvergenceMode;
        convergenceOpportunityMode: boolean;
    };
    filters: Map<string, MetadataFilter>;
    filteredObjectIds: Set<number> | null;
    selectedObjectIds: Set<number>;
    searchResult: SearchResult | undefined;
    keywordMatchIds: number[] | null;
    semanticAxes: {
        active: boolean;
        xAxis: string;
        yAxis: string;
        originalData: Data[] | null;
    };
    // Reference to the dataPoints array at snapshot time. Restored on undo
    // ONLY when the semantic-axes state changed (i.e. the agent re-projected
    // coordinates); otherwise left alone so an unrelated live-folder refresh
    // that landed after the snapshot isn't reverted.
    dataPoints: Data[];
    // Toolbar panel flags the open_panel directive can touch. qaSelected is
    // deliberately absent — the agent never opens/closes the chat itself.
    panels: {
        settingsSelected: boolean;
        listViewSelected: boolean;
        workbenchOpen: boolean;
        comparativeDatasetPanelOpen: boolean;
        metadataFiltersPanelOpen: boolean;
        projectionTransformPanelOpen: boolean;
    };
}

interface AgentActionsState {
    // Snapshot of the pre-batch view (null until the first agent batch).
    snapshot: AgentViewSnapshot | null;
    // User-facing one-liners of what the latest batch changed (from each
    // directive's `rationale`). Rendered as the gray note under the latest
    // chat answer.
    appliedSummary: string[];
    // True once the user clicked Undo for the latest batch.
    undone: boolean;
    // Monotonic batch counter. Async action steps (semantic-search fetch,
    // /manipulate fetch) capture it when they start and drop their result if
    // it moved on — an Undo or a newer batch invalidates in-flight work.
    generation: number;
}

interface AgentActionsStore extends AgentActionsState {
    beginBatch: (snapshot: AgentViewSnapshot, summary: string[]) => number;
    markUndone: () => void;
    isCurrent: (generation: number) => boolean;
    reset: () => void;
}

export const useAgentActionsStore = create<AgentActionsStore>((set, get) => ({
    snapshot: null,
    appliedSummary: [],
    undone: false,
    generation: 0,

    beginBatch: (snapshot, summary) => {
        const generation = get().generation + 1;
        set({ snapshot, appliedSummary: summary, undone: false, generation });
        return generation;
    },

    markUndone: () =>
        set((state) => ({
            undone: true,
            // Invalidate any in-flight async action steps from the batch.
            generation: state.generation + 1,
        })),

    isCurrent: (generation) => get().generation === generation,

    reset: () =>
        set((state) => ({
            snapshot: null,
            appliedSummary: [],
            undone: false,
            // Keep the counter monotonic so stale async steps stay invalid.
            generation: state.generation + 1,
        })),
}));

import { create } from 'zustand';
import { DisplayModeOptions } from '@/components/Settings/types/DisplayMode';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

// Which field colours the dots until the viewer picks another. Algorithmic
// Mirror (ADR-074) opens on "dot colour = platform": the social-media merge
// writes each row's platform into `group`, so the brand's default is the
// existing "group" colouring. Every other deployment keeps "cluster".
// Used by the initial state AND resetToDefaults (which must agree — see
// the enableTopicSelection note below).
const DEFAULT_COLOR_BY_FIELD = ACTIVE_BRAND.slug === 'mirror' ? 'group' : 'cluster';

// Contour rendering mode type
export type ContourRenderMode = 'throttle' | 'debounce';

// Color-by field type
export type ColorByFieldType = 'discrete' | 'continuous' | null;

// Clustering view method
export type ClusteringViewMethod = 'group' | 'hdbscan' | 'kmeans';

// Labelling method
export type LabellingMethod = 'top_down' | 'bottom_up';

// Thumbnail fill factor: fraction of its grid cell (snap mode) or average
// inter-item spacing (virtual-cell mode) that each thumbnail fills. 0.82 is
// the historical hardcoded value; 1.0 makes neighbouring thumbnails touch.
export const THUMBNAIL_FILL_MIN = 0.3;
export const THUMBNAIL_FILL_MAX = 1.0;
export const THUMBNAIL_FILL_DEFAULT = 0.82;

// Convergence Lens (two-dataset overlay heatmap)
export type ConvergenceMode = 'convergence' | 'density' | 'gap';
export const CONVERGENCE_OPACITY_DEFAULT = 0.45;

interface VisualizationConfigState {
    // Display configuration
    displayMode: DisplayModeOptions;
    selectedPalette: string;
    forceThumbnailsVisible: boolean;

    // Clustering configuration (new unified)
    clusteringViewMethod: ClusteringViewMethod;
    // Legacy booleans (derived from clusteringViewMethod for backward compat)
    useClusterTopic: boolean;
    useClustering: boolean;
    enableTopicSelection: boolean;
    labellingMethod: LabellingMethod;

    // Shared visualization state (written by Visualization, read by Legend)
    activeHierarchyLevel: number;
    subClusterColorMap: Map<string, Uint8Array>;
    // level → (objectId → subClusterKey). Carries parent keys for points not
    // subdivided at a given level, so the legend can list every on-screen color.
    subClusterAssignments: Map<number, Map<number, string>>;

    // Color-by configuration
    colorByField: string;
    colorByFieldType: ColorByFieldType;
    // Optional user-adjusted clamping range for continuous color scales.
    // When set, values map to the full palette across [min, max] and clamp
    // outside it — used by the legend's dual-handle range slider.
    colorRangeOverride: { min: number; max: number } | null;
    // User-defined legend draw order (legend keys, topmost first). Set by the
    // Legend's drag handles; the Visualization sorts the dot layer so the
    // topmost entry's points render above every other category. null = the
    // default order (no explicit z-ordering).
    legendZOrder: string[] | null;

    // Size-by configuration
    sizeByField: string;
    sizeByFieldType: ColorByFieldType;

    // Contour rendering configuration
    contourRenderMode: ContourRenderMode;
    contourRenderInterval: number;

    // Summarization configuration
    autoSummarization: boolean;

    // Snap-to-grid configuration
    snapToGrid: boolean;

    // Thumbnail fill factor (see THUMBNAIL_FILL_* constants above). Only
    // meaningful while Show Thumbnails is on (world-sized thumbnail modes).
    thumbnailFill: number;

    // Convergence Lens: heatmap over the regions where the two displayed
    // datasets converge (only meaningful with exactly 2 datasets displayed).
    convergenceVisible: boolean;
    convergenceMode: ConvergenceMode;
    convergenceOpacity: number;
    // Value/readiness weighting (addendum A5): optional numeric metadata
    // field per side (null = unweighted), or the server-side 'opportunity'
    // preset which detects the flagship fields and ranks by value×readiness.
    convergenceWeightFieldA: string | null;
    convergenceWeightFieldB: string | null;
    convergenceOpportunityMode: boolean;
}

interface VisualizationConfigStore extends VisualizationConfigState {
    // Display actions
    setDisplayMode: (mode: DisplayModeOptions) => void;
    setSelectedPalette: (palette: string) => void;
    setForceThumbnailsVisible: (visible: boolean) => void;

    // Clustering actions (new unified)
    setClusteringViewMethod: (method: ClusteringViewMethod) => void;
    // Legacy clustering actions (kept for backward compat)
    setUseClusterTopic: (useCluster: boolean) => void;
    setUseClustering: (useKMeans: boolean) => void;
    setEnableTopicSelection: (enable: boolean) => void;
    setLabellingMethod: (method: LabellingMethod) => void;

    // Shared visualization state setters
    setActiveHierarchyLevel: (level: number) => void;
    setSubClusterColorMap: (map: Map<string, Uint8Array>) => void;
    setSubClusterAssignments: (
        assignments: Map<number, Map<number, string>>
    ) => void;

    // Color-by actions
    setColorByField: (field: string, type: ColorByFieldType) => void;
    setColorRangeOverride: (
        range: { min: number; max: number } | null
    ) => void;
    setLegendZOrder: (order: string[] | null) => void;

    // Size-by actions
    setSizeByField: (field: string, type: ColorByFieldType) => void;

    // Contour rendering actions
    setContourRenderMode: (mode: ContourRenderMode) => void;
    setContourRenderInterval: (interval: number) => void;

    // Summarization actions
    setAutoSummarization: (auto: boolean) => void;
    toggleAutoSummarization: () => void;

    // Snap-to-grid actions
    setSnapToGrid: (snap: boolean) => void;
    toggleSnapToGrid: () => void;

    // Thumbnail fill actions
    setThumbnailFill: (fill: number) => void;

    // Convergence Lens actions
    setConvergenceVisible: (visible: boolean) => void;
    setConvergenceMode: (mode: ConvergenceMode) => void;
    setConvergenceOpacity: (opacity: number) => void;
    setConvergenceWeightFieldA: (field: string | null) => void;
    setConvergenceWeightFieldB: (field: string | null) => void;
    setConvergenceOpportunityMode: (enabled: boolean) => void;

    // Toggle actions
    toggleThumbnailsVisible: () => void;
    toggleClusterTopic: () => void;
    toggleClustering: () => void;
    toggleTopicSelection: () => void;

    // Utility actions
    resetToDefaults: () => void;
    disableAllClustering: () => void;
    enableClusterTopicOnly: () => void;
    enableClusteringOnly: () => void;
}

export const useVisualizationConfigStore = create<VisualizationConfigStore>(
    (set) => ({
        // Initial state
        displayMode: DisplayModeOptions.TOPOLOGICAL_MAP,
        selectedPalette: 'Rainbow',
        forceThumbnailsVisible: false,
        clusteringViewMethod: 'hdbscan',
        useClusterTopic: true,
        useClustering: false,
        enableTopicSelection: true,
        labellingMethod: 'top_down',
        activeHierarchyLevel: 0,
        subClusterColorMap: new Map(),
        subClusterAssignments: new Map(),
        colorByField: DEFAULT_COLOR_BY_FIELD,
        colorByFieldType: null,
        colorRangeOverride: null,
        legendZOrder: null,
        sizeByField: 'none',
        sizeByFieldType: null,
        contourRenderMode: 'throttle',
        contourRenderInterval: 200,
        autoSummarization: false,
        snapToGrid: false,
        thumbnailFill: THUMBNAIL_FILL_DEFAULT,
        convergenceVisible: false,
        convergenceMode: 'convergence',
        convergenceOpacity: CONVERGENCE_OPACITY_DEFAULT,
        convergenceWeightFieldA: null,
        convergenceWeightFieldB: null,
        convergenceOpportunityMode: false,

        // Display actions
        setDisplayMode: (mode) => set({ displayMode: mode }),
        setSelectedPalette: (palette) => set({ selectedPalette: palette }),
        setForceThumbnailsVisible: (visible) =>
            set({ forceThumbnailsVisible: visible }),

        // Clustering actions (new unified)
        setClusteringViewMethod: (method) => {
            // Derive legacy booleans from the new method. Changing the method
            // changes the legend key space, so the custom draw order resets.
            if (method === 'group') {
                set({ clusteringViewMethod: method, useClusterTopic: false, useClustering: false, legendZOrder: null });
            } else if (method === 'hdbscan') {
                set({ clusteringViewMethod: method, useClusterTopic: true, useClustering: false, legendZOrder: null });
            } else if (method === 'kmeans') {
                set({ clusteringViewMethod: method, useClusterTopic: false, useClustering: true, legendZOrder: null });
            }
        },

        // Legacy clustering actions
        setUseClusterTopic: (useCluster) =>
            set({ useClusterTopic: useCluster }),
        setUseClustering: (useKMeans) =>
            set({ useClustering: useKMeans }),
        setEnableTopicSelection: (enable) =>
            set({ enableTopicSelection: enable }),
        setLabellingMethod: (method) =>
            set({ labellingMethod: method }),

        // Shared visualization state setters
        setActiveHierarchyLevel: (level) =>
            set({ activeHierarchyLevel: level }),
        setSubClusterColorMap: (map) =>
            set({ subClusterColorMap: map }),
        setSubClusterAssignments: (assignments) =>
            set({ subClusterAssignments: assignments }),

        // Color-by actions
        setColorByField: (field, type) =>
            set({
                colorByField: field,
                colorByFieldType: type,
                // Switching fields invalidates the previous clamping range
                // and the custom legend draw order (different key space).
                colorRangeOverride: null,
                legendZOrder: null,
            }),
        setColorRangeOverride: (range) => set({ colorRangeOverride: range }),
        setLegendZOrder: (order) => set({ legendZOrder: order }),

        // Size-by actions
        setSizeByField: (field, type) => set({ sizeByField: field, sizeByFieldType: type }),

        // Contour rendering actions
        setContourRenderMode: (mode) => set({ contourRenderMode: mode }),
        setContourRenderInterval: (interval) =>
            set({ contourRenderInterval: Math.max(50, Math.min(1000, interval)) }),

        // Summarization actions
        setAutoSummarization: (auto) => set({ autoSummarization: auto }),
        toggleAutoSummarization: () =>
            set((state) => ({ autoSummarization: !state.autoSummarization })),

        // Snap-to-grid actions
        setSnapToGrid: (snap) => set({ snapToGrid: snap }),
        toggleSnapToGrid: () =>
            set((state) => ({ snapToGrid: !state.snapToGrid })),

        // Thumbnail fill actions
        setThumbnailFill: (fill) =>
            set({
                thumbnailFill: Math.max(
                    THUMBNAIL_FILL_MIN,
                    Math.min(THUMBNAIL_FILL_MAX, fill)
                ),
            }),

        // Convergence Lens actions
        setConvergenceVisible: (visible) =>
            set({ convergenceVisible: visible }),
        setConvergenceMode: (mode) => set({ convergenceMode: mode }),
        setConvergenceOpacity: (opacity) =>
            set({ convergenceOpacity: Math.max(0, Math.min(1, opacity)) }),
        setConvergenceWeightFieldA: (field) =>
            set({ convergenceWeightFieldA: field }),
        setConvergenceWeightFieldB: (field) =>
            set({ convergenceWeightFieldB: field }),
        setConvergenceOpportunityMode: (enabled) =>
            set({ convergenceOpportunityMode: enabled }),

        // Toggle actions
        toggleThumbnailsVisible: () =>
            set((state) => ({
                forceThumbnailsVisible: !state.forceThumbnailsVisible,
            })),
        toggleClusterTopic: () =>
            set((state) => ({
                useClusterTopic: !state.useClusterTopic,
            })),
        toggleClustering: () =>
            set((state) => ({
                useClustering: !state.useClustering,
            })),
        toggleTopicSelection: () =>
            set((state) => ({
                enableTopicSelection: !state.enableTopicSelection,
            })),

        // Utility actions
        resetToDefaults: () =>
            set({
                displayMode: DisplayModeOptions.TOPOLOGICAL_MAP,
                selectedPalette: 'Rainbow',
                forceThumbnailsVisible: false,
                clusteringViewMethod: 'hdbscan',
                useClusterTopic: true,
                useClustering: false,
                // Topic/label selection is enabled by default. This MUST match
                // the initial-state default above: resetToDefaults() runs in the
                // visualization feature's unmount cleanup and writes back into
                // this module-level singleton store, so a `false` here would
                // permanently disable topic selection on every mount after the
                // first navigation away. See ADR-062.
                enableTopicSelection: true,
                labellingMethod: 'top_down',
                activeHierarchyLevel: 0,
                subClusterColorMap: new Map(),
                subClusterAssignments: new Map(),
                colorByField: DEFAULT_COLOR_BY_FIELD,
                colorByFieldType: null,
                colorRangeOverride: null,
                legendZOrder: null,
                sizeByField: 'none',
                sizeByFieldType: null,
                contourRenderMode: 'throttle',
                contourRenderInterval: 200,
                autoSummarization: false,
                snapToGrid: false,
                thumbnailFill: THUMBNAIL_FILL_DEFAULT,
                // MUST match the initial-state defaults above (same
                // unmount-cleanup singleton caveat as enableTopicSelection).
                convergenceVisible: false,
                convergenceMode: 'convergence',
                convergenceOpacity: CONVERGENCE_OPACITY_DEFAULT,
                convergenceWeightFieldA: null,
                convergenceWeightFieldB: null,
                convergenceOpportunityMode: false,
            }),

        disableAllClustering: () =>
            set({
                clusteringViewMethod: 'group',
                useClusterTopic: false,
                useClustering: false,
                enableTopicSelection: false,
            }),

        enableClusterTopicOnly: () =>
            set({
                clusteringViewMethod: 'hdbscan',
                useClusterTopic: true,
                useClustering: false,
            }),

        enableClusteringOnly: () =>
            set({
                clusteringViewMethod: 'kmeans',
                useClusterTopic: false,
                useClustering: true,
            }),
    })
);

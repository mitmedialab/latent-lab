import { create } from 'zustand';

interface UIPanelState {
    // Panel visibility states
    settingsSelected: boolean;
    qaSelected: boolean;
    listViewSelected: boolean;
    sidebarOpen: boolean;
    topNavOpen: boolean;
    timeNavOpen: boolean;
    selectionPanelOpen: boolean;
    workbenchOpen: boolean;
    comparativeDatasetPanelOpen: boolean;
    metadataFiltersPanelOpen: boolean;
    projectionTransformPanelOpen: boolean;

    // Layout configuration
    tableHeight: number;
    legendHeight: number;
    summaryHeight: number;
}

interface UIPanelStore extends UIPanelState {
    // Panel toggle actions
    setSettingsSelected: (selected: boolean) => void;
    setQaSelected: (selected: boolean) => void;
    setListViewSelected: (selected: boolean) => void;
    setSidebarOpen: (open: boolean) => void;
    setTopNavOpen: (open: boolean) => void;
    setTimeNavOpen: (open: boolean) => void;
    setSelectionPanelOpen: (open: boolean) => void;
    setWorkbenchOpen: (open: boolean) => void;
    setComparativeDatasetPanelOpen: (open: boolean) => void;
    setMetadataFiltersPanelOpen: (open: boolean) => void;
    setProjectionTransformPanelOpen: (open: boolean) => void;

    // Layout actions
    setTableHeight: (height: number) => void;
    setLegendHeight: (height: number) => void;
    setSummaryHeight: (height: number) => void;

    // Utility actions
    closeAllPanels: () => void;
    toggleSettings: () => void;
    toggleQa: () => void;
    toggleListView: () => void;
    toggleSidebar: () => void;
    toggleSelectionPanel: () => void;
    toggleWorkbench: () => void;
    toggleComparativeDatasetPanel: () => void;
    toggleMetadataFiltersPanel: () => void;
    toggleProjectionTransformPanel: () => void;
}

export const useUIPanelStore = create<UIPanelStore>((set) => ({
    // Initial state
    settingsSelected: false,
    qaSelected: false,
    listViewSelected: false,
    sidebarOpen: false,
    topNavOpen: false,
    timeNavOpen: false,
    selectionPanelOpen: false,
    workbenchOpen: false,
    comparativeDatasetPanelOpen: false,
    metadataFiltersPanelOpen: false,
    projectionTransformPanelOpen: false,
    tableHeight: 150,
    legendHeight: 0,
    summaryHeight: 0,

    // Setter actions
    setSettingsSelected: (selected) => set({ settingsSelected: selected }),
    setQaSelected: (selected) => set({ qaSelected: selected }),
    setListViewSelected: (selected) => set({ listViewSelected: selected }),
    setSidebarOpen: (open) => set({ sidebarOpen: open }),
    setTopNavOpen: (open) => set({ topNavOpen: open }),
    setTimeNavOpen: (open) => set({ timeNavOpen: open }),
    setSelectionPanelOpen: (open) => set({ selectionPanelOpen: open }),
    setWorkbenchOpen: (open) => set({ workbenchOpen: open }),
    setComparativeDatasetPanelOpen: (open) => set({ comparativeDatasetPanelOpen: open }),
    setMetadataFiltersPanelOpen: (open) => set({ metadataFiltersPanelOpen: open }),
    setProjectionTransformPanelOpen: (open) => set({ projectionTransformPanelOpen: open }),
    setTableHeight: (height) => set({ tableHeight: height }),
    setLegendHeight: (height) => set({ legendHeight: height }),
    setSummaryHeight: (height) => set({ summaryHeight: height }),

    // Toggle actions
    toggleSettings: () =>
        set((state) => ({ settingsSelected: !state.settingsSelected })),
    toggleQa: () => set((state) => ({ qaSelected: !state.qaSelected })),
    toggleListView: () =>
        set((state) => ({ listViewSelected: !state.listViewSelected })),
    toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
    toggleSelectionPanel: () =>
        set((state) => ({ selectionPanelOpen: !state.selectionPanelOpen })),
    toggleWorkbench: () =>
        set((state) => ({ workbenchOpen: !state.workbenchOpen })),
    toggleComparativeDatasetPanel: () =>
        set((state) => ({ comparativeDatasetPanelOpen: !state.comparativeDatasetPanelOpen })),
    toggleMetadataFiltersPanel: () =>
        set((state) => ({ metadataFiltersPanelOpen: !state.metadataFiltersPanelOpen })),
    toggleProjectionTransformPanel: () =>
        set((state) => ({ projectionTransformPanelOpen: !state.projectionTransformPanelOpen })),

    // Utility actions
    closeAllPanels: () =>
        set({
            settingsSelected: false,
            qaSelected: false,
            listViewSelected: false,
            sidebarOpen: false,
            topNavOpen: false,
            timeNavOpen: false,
            selectionPanelOpen: false,
            workbenchOpen: false,
            comparativeDatasetPanelOpen: false,
            metadataFiltersPanelOpen: false,
            projectionTransformPanelOpen: false,
            tableHeight: 150,
        }),
}));

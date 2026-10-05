import { create } from 'zustand';

interface LoadingStateData {
    // Core visualization loading states
    loadingModalOpen: boolean;
    visualizationLoaded: boolean;
    atlasLoading: boolean;

    // Loading state metadata
    loadingStartTime: number | null;
    loadingMessage: string;
}

interface LoadingStateStore extends LoadingStateData {
    // Basic setters
    setLoadingModalOpen: (open: boolean) => void;
    setVisualizationLoaded: (loaded: boolean) => void;
    setAtlasLoading: (loading: boolean) => void;
    setLoadingMessage: (message: string) => void;

    // Combined actions
    startInitialLoading: (message?: string) => void;
    completeInitialLoading: () => void;
    showLoadingModal: (message?: string) => void;
    hideLoadingModal: () => void;

    // Atlas-specific actions
    startAtlasLoading: () => void;
    completeAtlasLoading: () => void;

    // Visualization lifecycle
    startVisualizationLoading: () => void;
    completeVisualizationLoading: () => void;

    // Utility getters
    isAnyLoading: boolean;
    isInitializing: boolean;
    loadingDuration: number | null;

    // Reset and state management
    resetLoadingStates: () => void;
    resetAllLoading: () => void;
}

export const useLoadingStateStore = create<LoadingStateStore>((set, get) => ({
    // Initial state
    loadingModalOpen: false,
    visualizationLoaded: false,
    atlasLoading: false,
    loadingStartTime: null,
    loadingMessage: 'Loading...',

    // Computed getters
    get isAnyLoading() {
        const { loadingModalOpen, atlasLoading, visualizationLoaded } = get();
        return loadingModalOpen || atlasLoading || !visualizationLoaded;
    },

    get isInitializing() {
        const { loadingModalOpen, visualizationLoaded } = get();
        return loadingModalOpen || !visualizationLoaded;
    },

    get loadingDuration() {
        const { loadingStartTime } = get();
        return loadingStartTime ? Date.now() - loadingStartTime : null;
    },

    // Basic setters
    setLoadingModalOpen: (open) => set({ loadingModalOpen: open }),
    setVisualizationLoaded: (loaded) => set({ visualizationLoaded: loaded }),
    setAtlasLoading: (loading) => set({ atlasLoading: loading }),
    setLoadingMessage: (message) => set({ loadingMessage: message }),

    // Combined actions
    startInitialLoading: (message = 'Loading...') =>
        set({
            loadingModalOpen: true,
            visualizationLoaded: false,
            loadingStartTime: Date.now(),
            loadingMessage: message,
        }),

    completeInitialLoading: () =>
        set({
            loadingModalOpen: false,
            visualizationLoaded: true,
            loadingStartTime: null,
        }),

    showLoadingModal: (message = 'Loading...') =>
        set({
            loadingModalOpen: true,
            loadingMessage: message,
            loadingStartTime: Date.now(),
        }),

    hideLoadingModal: () =>
        set({
            loadingModalOpen: false,
            loadingStartTime: null,
        }),

    // Atlas-specific actions
    startAtlasLoading: () => set({ atlasLoading: true }),

    completeAtlasLoading: () => set({ atlasLoading: false }),

    // Visualization lifecycle
    startVisualizationLoading: () =>
        set({
            visualizationLoaded: false,
            loadingMessage: 'Loading visualization...',
        }),

    completeVisualizationLoading: () =>
        set({
            visualizationLoaded: true,
            loadingModalOpen: false, // Auto-hide modal when visualization loads
            loadingStartTime: null,
        }),

    // Reset and state management
    resetLoadingStates: () =>
        set({
            loadingModalOpen: false,
            atlasLoading: false,
            loadingStartTime: null,
            loadingMessage: 'Loading...',
        }),

    resetAllLoading: () =>
        set({
            loadingModalOpen: false,
            visualizationLoaded: false,
            atlasLoading: false,
            loadingStartTime: null,
            loadingMessage: 'Loading...',
        }),
}));

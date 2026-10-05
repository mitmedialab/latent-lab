import { create } from 'zustand';
import Data from '@/types/Data';

interface SemanticAxesState {
    // Core semantic axes state
    semanticAxesActive: boolean;
    xAxis: string;
    yAxis: string;
    isSemanticAxesSubmitting: boolean;
    // Pre-projection coordinate snapshot, captured the first time a
    // projection is applied and used to restore the map on Reset. Lives in
    // the store (not a component ref) so the Semantic Axes panel and the
    // chat agent share one snapshot: whichever applied the axes, either can
    // reset them (ADR-065).
    originalData: Data[] | null;
}

interface SemanticAxesStore extends SemanticAxesState {
    // Basic setters
    setSemanticAxesActive: (active: boolean) => void;
    setXAxis: (xAxis: string) => void;
    setYAxis: (yAxis: string) => void;
    setIsSemanticAxesSubmitting: (submitting: boolean) => void;

    // Snapshot management. captureOriginalData only stores on the FIRST
    // projection (subsequent re-projections keep the original), matching the
    // panel's old originalDataRef semantics.
    captureOriginalData: (data: Data[]) => void;
    clearOriginalData: () => void;

    // Convenience actions
    activateSemanticAxes: (xAxis: string, yAxis: string) => void;
    deactivateSemanticAxes: () => void;
    updateAxes: (xAxis: string, yAxis: string) => void;
    resetSemanticAxes: () => void;

    // Submission lifecycle
    startSubmission: () => void;
    completeSubmission: () => void;
    failSubmission: () => void;

    // Axis management
    setTimeAxis: (yAxis: string) => void;
    clearAxes: () => void;
    swapAxes: () => void;

    // Utility getters
    isTimeAxis: () => boolean;
    hasActiveAxes: () => boolean;
    hasValidAxes: () => boolean;
    canSubmit: () => boolean;
    canDeactivate: () => boolean;
    getAxesConfig: () => { xAxis: string; yAxis: string; active: boolean };
}

export const useSemanticAxesStore = create<SemanticAxesStore>((set, get) => ({
    // Initial state
    semanticAxesActive: false,
    xAxis: '',
    yAxis: '',
    isSemanticAxesSubmitting: false,
    originalData: null,

    // Basic setters
    setSemanticAxesActive: (active) => set({ semanticAxesActive: active }),
    setXAxis: (xAxis) => set({ xAxis }),
    setYAxis: (yAxis) => set({ yAxis }),
    setIsSemanticAxesSubmitting: (submitting) =>
        set({ isSemanticAxesSubmitting: submitting }),

    captureOriginalData: (data) =>
        set((state) =>
            state.originalData === null
                ? { originalData: data.map((d) => ({ ...d })) }
                : state
        ),
    clearOriginalData: () => set({ originalData: null }),

    // Convenience actions
    activateSemanticAxes: (xAxis, yAxis) =>
        set({
            semanticAxesActive: true,
            xAxis,
            yAxis,
        }),

    deactivateSemanticAxes: () =>
        set({
            semanticAxesActive: false,
            xAxis: '',
            yAxis: '',
            isSemanticAxesSubmitting: false,
        }),

    updateAxes: (xAxis, yAxis) => {
        // Handle logic for updating axes similar to SemanticAxes component
        let updatedXAxis = xAxis;
        let updatedYAxis = yAxis;

        // If both axes are empty, deactivate
        if (!updatedXAxis && !updatedYAxis) {
            set({
                semanticAxesActive: false,
                xAxis: '',
                yAxis: '',
            });
            return;
        }

        // If only one axis is provided, use it for both
        if (!updatedXAxis) updatedXAxis = updatedYAxis;
        if (!updatedYAxis) updatedYAxis = updatedXAxis;

        set({
            semanticAxesActive: true,
            xAxis: updatedXAxis,
            yAxis: updatedYAxis,
        });
    },

    resetSemanticAxes: () =>
        set({
            semanticAxesActive: false,
            xAxis: '',
            yAxis: '',
            isSemanticAxesSubmitting: false,
            originalData: null,
        }),

    // Submission lifecycle
    startSubmission: () => set({ isSemanticAxesSubmitting: true }),

    completeSubmission: () => set({ isSemanticAxesSubmitting: false }),

    failSubmission: () => set({ isSemanticAxesSubmitting: false }),

    // Axis management
    setTimeAxis: (yAxis) =>
        set({
            semanticAxesActive: true,
            xAxis: 'time',
            yAxis,
        }),

    clearAxes: () =>
        set({
            xAxis: '',
            yAxis: '',
        }),

    swapAxes: () => {
        const { xAxis, yAxis } = get();
        set({
            xAxis: yAxis,
            yAxis: xAxis,
        });
    },

    // Utility getters
    isTimeAxis: () => get().xAxis === 'time',

    hasActiveAxes: () => {
        const { xAxis, yAxis } = get();
        return !!(xAxis && yAxis);
    },

    hasValidAxes: () => {
        const { xAxis, yAxis } = get();
        return !!(xAxis || yAxis);
    },

    canSubmit: () => {
        const { semanticAxesActive, isSemanticAxesSubmitting } = get();
        return semanticAxesActive && !isSemanticAxesSubmitting;
    },

    canDeactivate: () => {
        const { isSemanticAxesSubmitting } = get();
        return !isSemanticAxesSubmitting;
    },

    getAxesConfig: () => {
        const { xAxis, yAxis, semanticAxesActive } = get();
        return { xAxis, yAxis, active: semanticAxesActive };
    },
}));

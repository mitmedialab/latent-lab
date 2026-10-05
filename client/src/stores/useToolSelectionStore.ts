import { create } from 'zustand';

interface ToolSelectionState {
    // Tool states
    cursorSelected: boolean;
    lassoSelected: boolean;
    boxSelectSelected: boolean;
    addSelected: boolean;
    exportSelected: boolean;
}

interface ToolSelectionStore extends ToolSelectionState {
    // Tool setter actions
    setCursorSelected: (selected: boolean) => void;
    setLassoSelected: (selected: boolean) => void;
    setBoxSelectSelected: (selected: boolean) => void;
    setAddSelected: (selected: boolean) => void;
    setExportSelected: (selected: boolean) => void;

    // Tool toggle actions
    toggleCursor: () => void;
    toggleLasso: () => void;
    toggleAdd: () => void;

    // Utility actions
    selectCursorOnly: () => void;
    selectLassoOnly: () => void;
    selectBoxSelectOnly: () => void;
    selectSinglePointOnly: () => void;
    clearAllTools: () => void;
}

export const useToolSelectionStore = create<ToolSelectionStore>((set) => ({
    // Initial state
    cursorSelected: true,
    lassoSelected: false,
    boxSelectSelected: false,
    addSelected: true,
    exportSelected: false,

    // Setter actions
    setCursorSelected: (selected) => set({ cursorSelected: selected }),
    setLassoSelected: (selected) => set({ lassoSelected: selected }),
    setBoxSelectSelected: (selected) => set({ boxSelectSelected: selected }),
    setAddSelected: (selected) => set({ addSelected: selected }),
    setExportSelected: (selected) => set({ exportSelected: selected }),

    // Toggle actions
    toggleCursor: () =>
        set((state) => ({ cursorSelected: !state.cursorSelected })),
    toggleLasso: () =>
        set((state) => ({ lassoSelected: !state.lassoSelected })),
    toggleAdd: () => set((state) => ({ addSelected: !state.addSelected })),

    // Utility actions - common tool selection patterns
    selectCursorOnly: () =>
        set({
            cursorSelected: true,
            lassoSelected: false,
            boxSelectSelected: false,
        }),

    selectLassoOnly: () =>
        set({
            cursorSelected: false,
            lassoSelected: true,
            boxSelectSelected: false,
        }),

    selectBoxSelectOnly: () =>
        set({
            cursorSelected: false,
            lassoSelected: false,
            boxSelectSelected: true,
        }),

    selectSinglePointOnly: () =>
        set({
            cursorSelected: false,
            lassoSelected: false,
            boxSelectSelected: false,
        }),

    clearAllTools: () =>
        set({
            cursorSelected: true,
            lassoSelected: false,
            boxSelectSelected: false,
            addSelected: true,
            exportSelected: false,
        }),
}));

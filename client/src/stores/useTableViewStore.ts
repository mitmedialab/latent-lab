import { create } from 'zustand';
import Column from '@/types/Column';

interface TableViewState {
    // Column configuration
    columns: Column[];
}

interface TableViewStore extends TableViewState {
    // Column actions
    setColumns: (columns: Column[]) => void;
    addColumn: (column: Column) => void;
    removeColumn: (columnId: string) => void;
    updateColumn: (columnId: string, updates: Partial<Column>) => void;
    clearColumns: () => void;

    // Utility getters
    getColumnById: (columnId: string) => Column | undefined;
    hasColumns: () => boolean;
    getColumnCount: () => number;
}

export const useTableViewStore = create<TableViewStore>((set, get) => ({
    // Initial state
    columns: [],

    // Column actions
    setColumns: (columns) => set({ columns }),

    addColumn: (column) =>
        set((state) => ({
            columns: [...state.columns, column],
        })),

    removeColumn: (columnId) =>
        set((state) => ({
            columns: state.columns.filter((col) => col.id !== columnId),
        })),

    updateColumn: (columnId, updates) =>
        set((state) => ({
            columns: state.columns.map((col) =>
                col.id === columnId ? { ...col, ...updates } : col
            ),
        })),

    clearColumns: () => set({ columns: [] }),

    // Utility getters
    getColumnById: (columnId) =>
        get().columns.find((col) => col.id === columnId),

    hasColumns: () => get().columns.length > 0,

    getColumnCount: () => get().columns.length,
}));

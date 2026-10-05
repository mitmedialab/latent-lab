import { create } from 'zustand';

import { ColumnFilter } from '@/types/table';

interface FilterState {
  columnFilters: ColumnFilter[];
  setColumnFilters: (filters: ColumnFilter[]) => void;
  clearFilters: () => void;
  removeIncompleteRowsFilter: boolean;
  setRemoveIncompleteRowsFilter: (removeIncompleteRowsFilter: boolean) => void;
}

export const useFilterStore = create<FilterState>((set) => ({
  removeIncompleteRowsFilter: false,
  columnFilters: [],

  setColumnFilters: (filters) => set({ columnFilters: filters }),
  setRemoveIncompleteRowsFilter: (removeIncompleteRowsFilter) =>
    set({ removeIncompleteRowsFilter }),

  clearFilters: () => set({ columnFilters: [] }),
}));

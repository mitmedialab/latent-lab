import { create } from 'zustand';

import { DataTransformation, DataValue } from '@/types/Dataset';
import { isRowComplete } from '@/utils/table';

interface SelectionState {
  selectedRows: Set<number>;
  selectedColumns: Set<string>;

  toggleRowSelection: (rowIndex: number) => void;
  toggleColumnSelection: (columnId: string) => void;
  clearSelections: () => void;
  selectDuplicateRows: (data: DataValue[]) => void;
  clearDuplicateSelections: (data: DataValue[]) => void;
}

export const useSelectionStore = create<SelectionState>((set) => ({
  selectedRows: new Set(),
  selectedColumns: new Set(),

  toggleRowSelection: (rowIndex) =>
    set((state) => {
      const newRows = new Set(state.selectedRows);
      if (newRows.has(rowIndex)) {
        newRows.delete(rowIndex);
      } else {
        newRows.add(rowIndex);
      }
      return { selectedRows: newRows };
    }),

  toggleColumnSelection: (columnId) =>
    set((state) => {
      const newColumns = new Set(state.selectedColumns);
      if (newColumns.has(columnId)) {
        newColumns.delete(columnId);
      } else {
        newColumns.add(columnId);
      }
      return { selectedColumns: newColumns };
    }),

  clearSelections: () =>
    set({ selectedRows: new Set(), selectedColumns: new Set() }),

  selectDuplicateRows: (data) => {
    const seen = new Set<string>();
    const duplicateIndices = new Set<number>();

    data.forEach((item, index) => {
      const key = JSON.stringify(item);
      if (seen.has(key)) {
        duplicateIndices.add(index);
      }
      seen.add(key);
    });

    set((state) => ({
      selectedRows: new Set([
        ...Array.from(state.selectedRows),
        ...Array.from(duplicateIndices),
      ]),
    }));
  },

  clearDuplicateSelections: (data) => {
    set((state) => {
      const seen = new Set<string>();
      const duplicateIndices = new Set<number>();

      data.forEach((item, index) => {
        const key = JSON.stringify(item);
        if (seen.has(key)) {
          duplicateIndices.add(index);
        }
        seen.add(key);
      });

      const newSelectedRows = new Set(
        Array.from(state.selectedRows).filter(
          (index) => !duplicateIndices.has(index)
        )
      );

      return { selectedRows: newSelectedRows };
    });
  },
}));

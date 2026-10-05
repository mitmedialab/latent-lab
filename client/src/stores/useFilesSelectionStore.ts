import { create } from 'zustand';

import { FileTableData } from '@/types/files';

interface SelectionState {
  selectedRows: Set<string>;

  toggleRowSelection: (rowIndex: string) => void;
  clearSelections: () => void;
  selectDuplicateRows: (data: FileTableData[]) => void;
  clearDuplicateSelections: (data: FileTableData[]) => void;
}

export const useFilesSelectionStore = create<SelectionState>((set) => ({
  selectedRows: new Set(),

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

  clearSelections: () => set({ selectedRows: new Set() }),

  selectDuplicateRows: (data) => {
    const seen = new Map<string, string>();
    const duplicateIds = new Set<string>();

    data.forEach((item) => {
      const key = `${item.fileName}.${item.fileType}-${item.size}`;
      if (seen.has(key)) {
        duplicateIds.add(item.id);
        duplicateIds.add(seen.get(key));
      } else {
        seen.set(key, item.id);
      }
    });

    set((state) => ({
      selectedRows: new Set([
        ...Array.from(state.selectedRows),
        ...Array.from(duplicateIds),
      ]),
    }));
  },

  clearDuplicateSelections: (data) => {
    set((state) => {
      const seen = new Map<string, string>();
      const duplicateIds = new Set<string>();

      data.forEach((item) => {
        const key = `${item.fileName}.${item.fileType}-${item.size}`;
        if (seen.has(key)) {
          duplicateIds.add(item.id);
          duplicateIds.add(seen.get(key));
        } else {
          seen.set(key, item.id);
        }
      });

      const newSelectedRows = new Set(
        Array.from(state.selectedRows).filter((id) => !duplicateIds.has(id))
      );

      return { selectedRows: newSelectedRows };
    });
  },
}));

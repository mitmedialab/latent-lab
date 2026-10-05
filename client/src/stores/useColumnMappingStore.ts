import { create } from 'zustand';

interface ColumnMappingStore {
  columnMappings: Record<string, string> | null;
  setColumnMappings: (mappings: Record<string, string>) => void;
  clearColumnMappings: () => void;
}

export const useColumnMappingStore = create<ColumnMappingStore>((set) => ({
  columnMappings: null,
  setColumnMappings: (mappings) => set({ columnMappings: mappings }),
  clearColumnMappings: () => set({ columnMappings: null }),
}));
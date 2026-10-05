import { create } from 'zustand';

// Numeric filter (range slider)
export interface NumericFilter {
    type: 'numeric';
    field: string;
    min: number;
    max: number;
    dataMin: number;
    dataMax: number;
    enabled: boolean;
}

// Categorical filter (multi-select checkboxes)
export interface CategoricalFilter {
    type: 'categorical';
    field: string;
    selectedValues: Set<string>;
    allValues: string[];
    enabled: boolean;
}

export type MetadataFilter = NumericFilter | CategoricalFilter;

interface MetadataFiltersState {
    filters: Map<string, MetadataFilter>;
    filteredObjectIds: Set<number> | null; // null means no filtering active
    // The MetadataFilters panel fetches per-object field values only when it
    // opens (they can be heavy). The chat agent needs them loaded to apply a
    // filter while the panel stays closed, so it flips `fieldsRequested` and
    // the panel component fetches as if it were open; the component reports
    // completion back through `fieldsLoaded` (ADR-065).
    fieldsRequested: boolean;
    fieldsLoaded: boolean;
}

interface MetadataFiltersStore extends MetadataFiltersState {
    setFilter: (field: string, filter: MetadataFilter) => void;
    requestFields: () => void;
    setFieldsLoaded: (loaded: boolean) => void;
    updateFilterRange: (field: string, min: number, max: number) => void;
    toggleCategoryValue: (field: string, value: string, selected: boolean) => void;
    selectAllCategories: (field: string) => void;
    deselectAllCategories: (field: string) => void;
    toggleFilter: (field: string, enabled: boolean) => void;
    removeFilter: (field: string) => void;
    clearAllFilters: () => void;
    setFilteredObjectIds: (ids: Set<number> | null) => void;
    hasActiveFilters: () => boolean;
}

export const useMetadataFiltersStore = create<MetadataFiltersStore>((set, get) => ({
    filters: new Map(),
    filteredObjectIds: null,
    fieldsRequested: false,
    fieldsLoaded: false,

    requestFields: () => set({ fieldsRequested: true }),
    setFieldsLoaded: (loaded) => set({ fieldsLoaded: loaded }),

    setFilter: (field, filter) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            newFilters.set(field, filter);
            return { filters: newFilters };
        }),

    updateFilterRange: (field, min, max) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            const existing = newFilters.get(field);
            if (existing && existing.type === 'numeric') {
                newFilters.set(field, { ...existing, min, max });
            }
            return { filters: newFilters };
        }),

    toggleCategoryValue: (field, value, selected) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            const existing = newFilters.get(field);
            if (existing && existing.type === 'categorical') {
                const newSelectedValues = new Set(existing.selectedValues);
                if (selected) {
                    newSelectedValues.add(value);
                } else {
                    newSelectedValues.delete(value);
                }
                newFilters.set(field, { ...existing, selectedValues: newSelectedValues });
            }
            return { filters: newFilters };
        }),

    selectAllCategories: (field) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            const existing = newFilters.get(field);
            if (existing && existing.type === 'categorical') {
                newFilters.set(field, {
                    ...existing,
                    selectedValues: new Set(existing.allValues)
                });
            }
            return { filters: newFilters };
        }),

    deselectAllCategories: (field) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            const existing = newFilters.get(field);
            if (existing && existing.type === 'categorical') {
                newFilters.set(field, {
                    ...existing,
                    selectedValues: new Set()
                });
            }
            return { filters: newFilters };
        }),

    toggleFilter: (field, enabled) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            const existing = newFilters.get(field);
            if (existing) {
                newFilters.set(field, { ...existing, enabled });
            }
            return { filters: newFilters };
        }),

    removeFilter: (field) =>
        set((state) => {
            const newFilters = new Map(state.filters);
            newFilters.delete(field);
            return { filters: newFilters };
        }),

    clearAllFilters: () =>
        set({ filters: new Map(), filteredObjectIds: null }),

    setFilteredObjectIds: (ids) =>
        set({ filteredObjectIds: ids }),

    hasActiveFilters: () => {
        const { filters } = get();
        const filterValues = Array.from(filters.values());
        for (const filter of filterValues) {
            if (!filter.enabled) continue;

            if (filter.type === 'numeric') {
                if (filter.min > filter.dataMin || filter.max < filter.dataMax) {
                    return true;
                }
            } else if (filter.type === 'categorical') {
                if (filter.selectedValues.size < filter.allValues.length) {
                    return true;
                }
            }
        }
        return false;
    },
}));

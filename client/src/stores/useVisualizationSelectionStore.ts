import { create } from 'zustand';
import FullData from '@/types/FullData';
import { GeometryMode } from '@/components/SistersViewSelector/utils';

interface VisualizationSelectionState {
    // Group selection state
    selectedGroups: Set<string | number>;
    allGroupNames: Set<string | number>;

    // Object selection state
    selectedObjectIds: Set<number>;
    objectsInList: Set<FullData>;

    // Sidebar object state
    sidebarObject: FullData | undefined;

    // Legend hover state — the legend category key of the datapoint currently
    // hovered on the map. Drives the legend lifting that entry to the top.
    hoveredLegendKey: string | number | null;

    // Legend search state — the legend keys that survive the legend's search
    // box, or null when no search is active. The map grays out every point
    // whose legend key is not in the set (see Legend/legendSearch.ts).
    legendSearchKeys: Set<string> | null;

    geometryMode: GeometryMode;
}

interface VisualizationSelectionStore extends VisualizationSelectionState {
    // Group selection actions
    setSelectedGroups: (groups: Set<string | number>) => void;
    addSelectedGroup: (group: string | number) => void;
    removeSelectedGroup: (group: string | number) => void;
    toggleSelectedGroup: (group: string | number) => void;
    clearSelectedGroups: () => void;

    // Group names management
    setAllGroupNames: (names: Set<string | number>) => void;
    addGroupName: (name: string | number) => void;
    removeGroupName: (name: string | number) => void;

    // Object selection actions
    setSelectedObjectIds: (ids: Set<number>) => void;
    addSelectedObjectId: (id: number) => void;
    removeSelectedObjectId: (id: number) => void;
    toggleSelectedObjectId: (id: number) => void;
    clearSelectedObjectIds: () => void;

    // Objects in list actions
    setObjectsInList: (objects: Set<FullData>) => void;
    addObjectToList: (object: FullData) => void;
    addObjectsToList: (objects: FullData[]) => void;
    removeObjectFromList: (object: FullData) => void;
    removeObjectsFromList: (objects: FullData[]) => void;
    toggleObjectInList: (object: FullData) => void;

    // Sidebar object actions
    setSidebarObject: (object: FullData | undefined) => void;
    clearSidebarObject: () => void;
    clearObjectsList: () => void;

    // Legend hover action
    setHoveredLegendKey: (key: string | number | null) => void;

    // Legend search action
    setLegendSearchKeys: (keys: Set<string> | null) => void;

    // Bulk operations
    clearAllSelections: () => void;
    selectMultipleGroups: (groups: (string | number)[]) => void;
    selectMultipleObjects: (ids: number[]) => void;

    // Utility getters
    hasSelectedGroups: () => boolean;
    hasSelectedObjects: () => boolean;
    hasObjectsInList: () => boolean;
    getSelectedGroupsArray: () => (string | number)[];
    getSelectedObjectIdsArray: () => number[];
    getObjectsInListArray: () => FullData[];

    setGeometryMode: (mode: GeometryMode) => void;
}

export const useVisualizationSelectionStore =
    create<VisualizationSelectionStore>((set, get) => ({
        // Initial state
        selectedGroups: new Set(),
        allGroupNames: new Set(),
        selectedObjectIds: new Set(),
        objectsInList: new Set(),
        sidebarObject: undefined,
        hoveredLegendKey: null,
        legendSearchKeys: null,

        geometryMode: 'centroid',

        // Group selection actions
        setSelectedGroups: (groups) => set({ selectedGroups: new Set(groups) }),

        addSelectedGroup: (group) =>
            set((state) => {
                const newGroups = new Set(state.selectedGroups);
                newGroups.add(group);
                return { selectedGroups: newGroups };
            }),

        removeSelectedGroup: (group) =>
            set((state) => {
                const newGroups = new Set(state.selectedGroups);
                newGroups.delete(group);
                return { selectedGroups: newGroups };
            }),

        toggleSelectedGroup: (group) =>
            set((state) => {
                const newGroups = new Set(state.selectedGroups);
                if (newGroups.has(group)) {
                    newGroups.delete(group);
                } else {
                    newGroups.add(group);
                }
                return { selectedGroups: newGroups };
            }),

        clearSelectedGroups: () => set({ selectedGroups: new Set() }),

        // Group names management
        setAllGroupNames: (names) => set({ allGroupNames: new Set(names) }),

        addGroupName: (name) =>
            set((state) => {
                const newNames = new Set(state.allGroupNames);
                newNames.add(name);
                return { allGroupNames: newNames };
            }),

        removeGroupName: (name) =>
            set((state) => {
                const newNames = new Set(state.allGroupNames);
                newNames.delete(name);
                return { allGroupNames: newNames };
            }),

        // Object selection actions
        setSelectedObjectIds: (ids) => set({ selectedObjectIds: new Set(ids) }),

        addSelectedObjectId: (id) =>
            set((state) => {
                const newIds = new Set(state.selectedObjectIds);
                newIds.add(id);
                return { selectedObjectIds: newIds };
            }),

        removeSelectedObjectId: (id) =>
            set((state) => {
                const newIds = new Set(state.selectedObjectIds);
                newIds.delete(id);
                return { selectedObjectIds: newIds };
            }),

        toggleSelectedObjectId: (id) =>
            set((state) => {
                const newIds = new Set(state.selectedObjectIds);
                if (newIds.has(id)) {
                    newIds.delete(id);
                } else {
                    newIds.add(id);
                }
                return { selectedObjectIds: newIds };
            }),

        clearSelectedObjectIds: () => set({ selectedObjectIds: new Set() }),

        // Objects in list actions
        setObjectsInList: (objects) => set({ objectsInList: new Set(objects) }),

        addObjectToList: (object) =>
            set((state) => {
                const newObjects = new Set(state.objectsInList);
                // Check if object already exists (by id) to avoid duplicates
                let exists = false;
                newObjects.forEach((item) => {
                    if (item.id === object.id) exists = true;
                });
                if (!exists) {
                    newObjects.add(object);
                }
                return { objectsInList: newObjects };
            }),

        addObjectsToList: (objects) =>
            set((state) => {
                const newObjects = new Set(state.objectsInList);
                // Index existing ids once: a per-insert linear scan made a
                // large lasso selection O(selection²).
                const existingIds = new Set<number>();
                newObjects.forEach((item) => existingIds.add(item.id));
                objects.forEach((obj) => {
                    if (!existingIds.has(obj.id)) {
                        existingIds.add(obj.id);
                        newObjects.add(obj);
                    }
                });
                return { objectsInList: newObjects };
            }),

        removeObjectFromList: (object) =>
            set((state) => {
                const newObjects = new Set(
                    Array.from(state.objectsInList).filter(
                        (item) => item.id !== object.id
                    )
                );
                return { objectsInList: newObjects };
            }),

        removeObjectsFromList: (objects) =>
            set((state) => {
                const idsToRemove = new Set(objects.map((obj) => obj.id));
                const newObjects = new Set(
                    Array.from(state.objectsInList).filter(
                        (item) => !idsToRemove.has(item.id)
                    )
                );
                return { objectsInList: newObjects };
            }),

        toggleObjectInList: (object) =>
            set((state) => {
                const existing = Array.from(state.objectsInList).find(
                    (item) => item.id === object.id
                );
                const newObjects = new Set(state.objectsInList);
                if (existing) {
                    newObjects.delete(existing);
                } else {
                    newObjects.add(object);
                }
                return { objectsInList: newObjects };
            }),

        clearObjectsList: () => set({ objectsInList: new Set() }),

        // Bulk operations
        clearAllSelections: () =>
            set({
                selectedGroups: new Set(),
                allGroupNames: new Set(),
                selectedObjectIds: new Set(),
                objectsInList: new Set(),
                sidebarObject: undefined,
                hoveredLegendKey: null,
                legendSearchKeys: null,
            }),

        selectMultipleGroups: (groups) =>
            set((state) => {
                const newGroups = new Set(state.selectedGroups);
                groups.forEach((group) => newGroups.add(group));
                return { selectedGroups: newGroups };
            }),

        selectMultipleObjects: (ids) =>
            set((state) => {
                const newIds = new Set(state.selectedObjectIds);
                ids.forEach((id) => newIds.add(id));
                return { selectedObjectIds: newIds };
            }),

        // Legend hover action — no-op (returns same state) when unchanged so
        // frequent mouse-move hover events don't churn subscribers.
        setHoveredLegendKey: (key) =>
            set((state) =>
                state.hoveredLegendKey === key ? state : { hoveredLegendKey: key }
            ),

        // Legend search action — a no-op when nothing changed so the Legend's
        // sync effect can't churn the map's colour update triggers.
        setLegendSearchKeys: (keys) =>
            set((state) => {
                const prev = state.legendSearchKeys;
                if (prev === keys) return state;
                if (
                    prev !== null &&
                    keys !== null &&
                    prev.size === keys.size &&
                    Array.from(keys).every((k) => prev.has(k))
                ) {
                    return state;
                }
                return { legendSearchKeys: keys === null ? null : new Set(keys) };
            }),

        // Sidebar object actions
        setSidebarObject: (object) => set({ sidebarObject: object }),
        clearSidebarObject: () => set({ sidebarObject: undefined }),

        // Utility getters
        hasSelectedGroups: () => get().selectedGroups.size > 0,
        hasSelectedObjects: () => get().selectedObjectIds.size > 0,
        hasObjectsInList: () => get().objectsInList.size > 0,
        getSelectedGroupsArray: () => Array.from(get().selectedGroups),
        getSelectedObjectIdsArray: () => Array.from(get().selectedObjectIds),
        getObjectsInListArray: () => Array.from(get().objectsInList),

        setGeometryMode: (mode) => set({ geometryMode: mode }),
    }));

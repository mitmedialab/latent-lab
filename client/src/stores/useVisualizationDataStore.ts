import { create } from 'zustand';
import Data from '@/types/Data';
import FormattedData from '@/components/Visualization/types/FormattedData';
import GeneratedIdea from '@/types/GeneratedIdea';

interface VisualizationDataState {
    // Core data state
    dataPoints: Data[];
    dataInView: FormattedData[];
    displayedDatasetIds: number[];

    // Generated projects (used in data transformation)
    generatedProjects: GeneratedIdea[];

    // Data metadata
    initialDataPoints: Data[]; // Store original data for resets

    // View state
    maxDate: number;

    // Computed getters (reactive to state changes)
    isMultiDataset: boolean;
}

interface VisualizationDataStore extends VisualizationDataState {
    // Basic setters
    setDataPoints: (dataPoints: Data[]) => void;
    setDataInView: (dataInView: FormattedData[]) => void;
    setDisplayedDatasetIds: (datasetIds: number[]) => void;
    setGeneratedProjects: (projects: GeneratedIdea[]) => void;
    setMaxDate: (maxDate: number) => void;

    // Data initialization
    initializeData: (dataPoints: Data[], maxDate?: number) => void;
    appendDataPoints: (newPoints: Data[]) => void;
    resetToInitialData: () => void;

    // Dataset management
    addDataset: (datasetId: number, newData: Data[]) => void;
    removeDataset: (datasetId: number) => void;
    addDisplayedDataset: (datasetId: number) => void;
    removeDisplayedDataset: (datasetId: number) => void;
    isDatasetDisplayed: (datasetId: number) => boolean;
    clearDisplayedDatasets: () => void;

    // Data transformation and filtering
    updateDataInViewFromVisible: (visibleFeatures: FormattedData[]) => void;
    filterDataInViewBySearch: (objectIds: number[]) => void;
    clearDataInViewFilter: () => void;

    // Generated projects management
    addGeneratedProject: (project: GeneratedIdea) => void;
    removeGeneratedProject: (index: number) => void;
    clearGeneratedProjects: () => void;

    // Data queries/getters
    getDataByDatasetId: (datasetId: number) => Data[];
    getDataByObjectIds: (objectIds: number[]) => Data[];
    getUniqueDatasetIds: () => number[];
    getTotalDataCount: () => number;
    getDataInViewCount: () => number;

    // Bulk operations
    replaceAllData: (newData: Data[]) => void;
    mergeDatasets: (
        datasets: Array<{ datasetId: number; data: Data[] }>
    ) => void;

    // Data validation and cleanup
    validateDataIntegrity: () => boolean;
    removeInvalidData: () => void;
    deduplicateData: () => void;

    // Reset and clear
    clearAllData: () => void;
    resetStore: () => void;
}

export const useVisualizationDataStore = create<VisualizationDataStore>(
    (set, get) => ({
        // Initial state
        dataPoints: [],
        dataInView: [],
        displayedDatasetIds: [],
        generatedProjects: [],
        initialDataPoints: [],
        maxDate: Infinity,

        // Computed getters
        get isMultiDataset() {
            return get().displayedDatasetIds.length > 1;
        },

        // Basic setters
        setDataPoints: (dataPoints) => set({ dataPoints }),
        setDataInView: (dataInView) => set({ dataInView }),
        setDisplayedDatasetIds: (datasetIds) =>
            set({ displayedDatasetIds: datasetIds }),
        setGeneratedProjects: (projects) =>
            set({ generatedProjects: projects }),
        setMaxDate: (maxDate) => set({ maxDate }),

        // Data initialization
        initializeData: (dataPoints, maxDate = Infinity) =>
            set({
                dataPoints,
                initialDataPoints: [...dataPoints], // Deep copy for reset
                maxDate,
                displayedDatasetIds: [], // Reset displayed datasets
                dataInView: [], // Reset view data
            }),

        appendDataPoints: (newPoints) => {
            // concat: one allocation + memcpy of references, and the
            // existing row objects keep their identity so downstream
            // derivations can extend rather than rebuild.
            const { dataPoints } = get();
            set({ dataPoints: dataPoints.concat(newPoints) });
        },

        resetToInitialData: () => {
            const { initialDataPoints, maxDate } = get();
            set({
                dataPoints: [...initialDataPoints],
                dataInView: [],
                displayedDatasetIds: [],
            });
        },

        // Dataset management
        addDataset: (datasetId, newData) => {
            const { dataPoints } = get();
            const filteredNewData = newData.filter(
                (item) => item.dataset_id === datasetId
            );
            const existingData = dataPoints.filter(
                (item) => item.dataset_id !== datasetId
            );
            set({
                dataPoints: [...existingData, ...filteredNewData],
            });
        },

        removeDataset: (datasetId) => {
            const { dataPoints, displayedDatasetIds } = get();
            set({
                dataPoints: dataPoints.filter(
                    (item) => item.dataset_id !== datasetId
                ),
                displayedDatasetIds: displayedDatasetIds.filter(
                    (id) => id !== datasetId
                ),
            });
        },

        addDisplayedDataset: (datasetId) => {
            const { displayedDatasetIds } = get();
            if (!displayedDatasetIds.includes(datasetId)) {
                set({
                    displayedDatasetIds: [...displayedDatasetIds, datasetId],
                });
            }
        },

        removeDisplayedDataset: (datasetId) => {
            const { displayedDatasetIds } = get();
            set({
                displayedDatasetIds: displayedDatasetIds.filter(
                    (id) => id !== datasetId
                ),
            });
        },

        isDatasetDisplayed: (datasetId) => {
            const { displayedDatasetIds } = get();
            return displayedDatasetIds.includes(datasetId);
        },

        clearDisplayedDatasets: () => set({ displayedDatasetIds: [] }),

        // Data transformation and filtering
        updateDataInViewFromVisible: (visibleFeatures) => {
            set({ dataInView: visibleFeatures });
        },

        filterDataInViewBySearch: (objectIds) => {
            const { dataInView } = get();
            const filtered = dataInView.filter((item) =>
                objectIds.includes(item.id)
            );
            set({ dataInView: filtered });
        },

        clearDataInViewFilter: () => {
            // This would restore dataInView to unfiltered state
            // Implementation depends on how the filtering workflow works
            // For now, this is a placeholder
        },

        // Generated projects management
        addGeneratedProject: (project) => {
            const { generatedProjects } = get();
            set({
                generatedProjects: [...generatedProjects, project],
            });
        },

        removeGeneratedProject: (index) => {
            const { generatedProjects } = get();
            const newProjects = [...generatedProjects];
            newProjects.splice(index, 1);
            set({ generatedProjects: newProjects });
        },

        clearGeneratedProjects: () => set({ generatedProjects: [] }),

        // Data queries/getters
        getDataByDatasetId: (datasetId) => {
            const { dataPoints } = get();
            return dataPoints.filter((item) => item.dataset_id === datasetId);
        },

        getDataByObjectIds: (objectIds) => {
            const { dataPoints } = get();
            return dataPoints.filter((item) =>
                objectIds.includes(item.object_id)
            );
        },

        getUniqueDatasetIds: () => {
            const { dataPoints } = get();
            return Array.from(
                new Set(dataPoints.map((item) => item.dataset_id))
            );
        },

        getTotalDataCount: () => {
            const { dataPoints } = get();
            return dataPoints.length;
        },

        getDataInViewCount: () => {
            const { dataInView } = get();
            return dataInView.length;
        },

        // Bulk operations
        replaceAllData: (newData) =>
            set({
                dataPoints: newData,
                dataInView: [], // Clear view data when replacing all data
            }),

        mergeDatasets: (datasets) => {
            const allData: Data[] = [];
            datasets.forEach(({ data }) => {
                allData.push(...data);
            });
            set({
                dataPoints: allData,
                displayedDatasetIds: datasets.map((d) => d.datasetId),
            });
        },

        // Data validation and cleanup
        validateDataIntegrity: () => {
            const { dataPoints } = get();
            return dataPoints.every(
                (item) =>
                    typeof item.object_id === 'number' &&
                    typeof item.x === 'number' &&
                    typeof item.y === 'number' &&
                    typeof item.dataset_id === 'number'
            );
        },

        removeInvalidData: () => {
            const { dataPoints } = get();
            const validData = dataPoints.filter(
                (item) =>
                    typeof item.object_id === 'number' &&
                    typeof item.x === 'number' &&
                    typeof item.y === 'number' &&
                    typeof item.dataset_id === 'number'
            );
            set({ dataPoints: validData });
        },

        deduplicateData: () => {
            const { dataPoints } = get();
            const seen = new Set();
            const deduplicatedData = dataPoints.filter((item) => {
                const key = `${item.object_id}-${item.dataset_id}`;
                if (seen.has(key)) {
                    return false;
                }
                seen.add(key);
                return true;
            });
            set({ dataPoints: deduplicatedData });
        },

        // Reset and clear
        clearAllData: () =>
            set({
                dataPoints: [],
                dataInView: [],
                displayedDatasetIds: [],
                generatedProjects: [],
            }),

        resetStore: () =>
            set({
                dataPoints: [],
                dataInView: [],
                displayedDatasetIds: [],
                generatedProjects: [],
                initialDataPoints: [],
                maxDate: Infinity,
            }),
    })
);

import { useState, useCallback, useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '@/lib/api';
import Data from '@/types/Data';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useTimelineStore } from '@/stores/useTimelineStore';

interface UseAddDatasetsOptions {
    datasetId: number;
}

interface UseAddDatasetsReturn {
    addDatasets: (datasetIds: number[]) => Promise<void>;
    isLoading: boolean;
    error: Error | null;
}

export function useAddDatasets({
    datasetId,
}: UseAddDatasetsOptions): UseAddDatasetsReturn {
    const [additionalDatasetIds, setAdditionalDatasetIds] = useState<number[]>(
        []
    );
    const [shouldFetch, setShouldFetch] = useState(false);

    // Store actions
    const { setDisplayedDatasetIds, setDataPoints } =
        useVisualizationDataStore();
    const { initializeTimeline } = useTimelineStore();

    // Build query string with additional dataset IDs
    const queryString =
        additionalDatasetIds.length > 0
            ? '?addl=' + additionalDatasetIds.join('&addl=')
            : '';

    const { data, isLoading, error, refetch, isSuccess, isError } = useQuery({
        queryKey: ['addDatasets', datasetId, additionalDatasetIds],
        queryFn: () =>
            api.get<Data[]>(`/dataset/${datasetId}/data${queryString}`),
        enabled: shouldFetch && !!datasetId,
    });

    // Handle successful query
    useEffect(() => {
        if (isSuccess && data && shouldFetch) {
            // Update displayed dataset IDs to include the new ones plus the current dataset
            const allDatasetIds = additionalDatasetIds.concat([datasetId]);
            setDisplayedDatasetIds(allDatasetIds);

            // Update data points
            setDataPoints(data);

            // Re-size the timeline over the combined data. The store owns
            // the mode decision (custom metadata field → date → id), so a
            // viewer-selected field survives overlay loads (ADR-075).
            initializeTimeline(data);

            // Reset fetch trigger
            setShouldFetch(false);
        }
    }, [
        isSuccess,
        data,
        shouldFetch,
        additionalDatasetIds,
        datasetId,
        setDisplayedDatasetIds,
        setDataPoints,
        initializeTimeline,
    ]);

    // Handle query error
    useEffect(() => {
        if (isError && shouldFetch) {
            console.error('Error adding datasets:', error);
            setShouldFetch(false);
        }
    }, [isError, error, shouldFetch]);

    const addDatasets = useCallback(
        async (datasetIds: number[]) => {
            if (!datasetId) {
                throw new Error('No dataset ID provided');
            }

            setAdditionalDatasetIds(datasetIds);
            setShouldFetch(true);

            // Trigger the query
            await refetch();
        },
        [datasetId, refetch]
    );

    return {
        addDatasets,
        isLoading,
        error,
    };
}

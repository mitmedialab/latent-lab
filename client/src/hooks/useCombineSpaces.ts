import { useState, useCallback } from 'react';
import { useQuery, useMutation } from '@tanstack/react-query';
import api from '@/lib/api';

interface UseCombineSpacesOptions {
    // Optional configuration for the hook
}

interface UseCombineSpacesReturn {
    combineSpaces: (datasetIds: number[]) => Promise<void>;
    isLoading: boolean;
    error: Error | null;
    isCheckingReducer: boolean;
    isCreatingReducer: boolean;
}

export function useCombineSpaces(
    options: UseCombineSpacesOptions = {}
): UseCombineSpacesReturn {
    const [datasetIds, setDatasetIds] = useState<number[]>([]);
    const [shouldCheckReducer, setShouldCheckReducer] = useState(false);

    // Build query string for checking existing reducer
    const queryString =
        datasetIds.length > 0
            ? '?' + datasetIds.map((id) => `dataset_id=${id}`).join('&')
            : '';

    // Query to check if reducer already exists
    const {
        data: reducerId,
        isLoading: isCheckingReducer,
        error: checkError,
        refetch: checkReducer,
    } = useQuery({
        queryKey: ['checkReducer', datasetIds],
        queryFn: () => api.get<number | null>(`/reducer${queryString}`),
        enabled: shouldCheckReducer && datasetIds.length > 0,
        retry: false, // Don't retry on error for this check
    });

    // Mutation to create new reducer
    const {
        mutateAsync: createReducer,
        isPending: isCreatingReducer,
        error: createError,
    } = useMutation({
        mutationFn: (dataset_ids: number[]) =>
            api.post('/reducer', { dataset_ids }),
        onSuccess: (response) => {
            console.log('Reducer created successfully:', response);
            setShouldCheckReducer(false);
        },
        onError: (error) => {
            console.error('Error creating reducer:', error);
            setShouldCheckReducer(false);
        },
    });

    const combineSpaces = useCallback(
        async (datasetIds: number[]) => {
            if (!datasetIds || datasetIds.length === 0) {
                throw new Error('No dataset IDs provided');
            }

            console.log('combine spaces', datasetIds);
            setDatasetIds(datasetIds);
            setShouldCheckReducer(true);

            try {
                // First check if reducer exists
                const result = await checkReducer();
                const existingReducerId = result.data;

                if (
                    existingReducerId === null ||
                    existingReducerId === undefined
                ) {
                    // Reducer doesn't exist, create a new one
                    console.log(
                        'Creating new reducer for datasets:',
                        datasetIds
                    );
                    await createReducer(datasetIds);
                } else {
                    // Reducer already exists
                    console.log(
                        'Reducer already exists with ID:',
                        existingReducerId
                    );
                }
            } catch (error) {
                console.error('Error in combineSpaces:', error);
                throw error;
            } finally {
                setShouldCheckReducer(false);
            }
        },
        [checkReducer, createReducer]
    );

    const isLoading = isCheckingReducer || isCreatingReducer;
    const error = checkError || createError;

    return {
        combineSpaces,
        isLoading,
        error,
        isCheckingReducer,
        isCreatingReducer,
    };
}

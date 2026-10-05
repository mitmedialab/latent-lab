import { useQuery } from '@tanstack/react-query';
import api, { ApiError } from '@/lib/api';
import ConvergenceResponse from '@/types/Convergence';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';

interface UseConvergenceReturn {
    convergence: ConvergenceResponse | undefined;
    isLoading: boolean;
    error: ApiError | null;
}

/**
 * Fetch the Convergence Lens field for the displayed dataset pair
 * (GET /dataset/{id}/convergence). Enabled only while the lens is toggled on
 * AND exactly two datasets are displayed (the primary + one overlay) — the
 * v1 feature scope. The server caches the computed artifact in object
 * storage, so a long client staleTime just avoids refetch chatter.
 */
export function useConvergence(
    datasetId: number | undefined,
    additionalDatasetIds: number[]
): UseConvergenceReturn {
    const convergenceVisible = useVisualizationConfigStore(
        (s) => s.convergenceVisible
    );
    const convergenceMode = useVisualizationConfigStore(
        (s) => s.convergenceMode
    );
    const weightFieldA = useVisualizationConfigStore(
        (s) => s.convergenceWeightFieldA
    );
    const weightFieldB = useVisualizationConfigStore(
        (s) => s.convergenceWeightFieldB
    );
    const opportunityMode = useVisualizationConfigStore(
        (s) => s.convergenceOpportunityMode
    );

    const secondaryId =
        additionalDatasetIds.length === 1 ? additionalDatasetIds[0] : undefined;

    // Weighting (addendum A5): Opportunity mode delegates field detection +
    // ranking defaults to the server preset; manual per-side field picks
    // send simple linear/min-max weight specs.
    const weightParams: Record<string, string> = {};
    if (opportunityMode) {
        weightParams.preset = 'opportunity';
    } else {
        if (weightFieldA) {
            weightParams.weight_a = JSON.stringify({
                field: weightFieldA,
                transform: 'linear',
                kernel: { type: 'none' },
            });
        }
        if (weightFieldB) {
            weightParams.weight_b = JSON.stringify({
                field: weightFieldB,
                transform: 'linear',
                kernel: { type: 'none' },
            });
        }
    }

    const { data, isLoading, error } = useQuery({
        queryKey: [
            'convergence',
            datasetId,
            secondaryId,
            convergenceMode,
            opportunityMode,
            weightFieldA,
            weightFieldB,
        ],
        queryFn: () =>
            api.get<ConvergenceResponse>(`/dataset/${datasetId}/convergence`, {
                params: {
                    addl: secondaryId!,
                    mode: convergenceMode,
                    ...weightParams,
                },
            }),
        enabled:
            convergenceVisible && !!datasetId && secondaryId !== undefined,
        staleTime: 30 * 60 * 1000, // server caches the artifact anyway
        // 4xx (401 auth, 422 model mismatch) won't heal on retry; retry only
        // transient failures, mirroring the retry: 3 house default.
        retry: (failureCount, err) => {
            const status = (err as ApiError)?.status;
            if (status && status >= 400 && status < 500) return false;
            return failureCount < 3;
        },
    });

    return {
        convergence: data,
        isLoading,
        error: (error as ApiError) || null,
    };
}

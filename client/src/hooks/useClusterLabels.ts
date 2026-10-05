import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { BASE_URL } from '@/constants';
import ClusterLabel from '@/types/ClusterLabel';
import { ClusteringViewMethod } from '@/stores/useVisualizationConfigStore';

interface UseClusterLabelsReturn {
    clusterLabels: ClusterLabel[];
    hierarchyDepth: number;
    isLoading: boolean;
}

const EMPTY_LABELS: ClusterLabel[] = [];

export async function fetchClusterLabels(
    datasetId: number,
    reducerId?: number | null
): Promise<ClusterLabel[]> {
    const qs = reducerId != null
        ? `?method=hdbscan&reducer_id=${reducerId}`
        : `?method=hdbscan`;
    const response = await fetch(
        `${BASE_URL}/dataset/${datasetId}/cluster-labels${qs}`,
        { credentials: 'include' }
    );
    if (!response.ok) return EMPTY_LABELS;
    return (await response.json()) as ClusterLabel[];
}

/**
 * The HDBSCAN hierarchy labels of a dataset (every level, with
 * member_object_ids — ~700 KB on a 100k-row dataset).
 *
 * react-query dedupes the request: the page (features/visualization.tsx)
 * and the map (Visualization/index.tsx) both call this with the same
 * arguments at mount, and the hand-rolled fetch they used to share
 * downloaded and parsed the payload twice (3.6 s + 6.8 s on the trace that
 * motivated this). `version` is part of the key so a bump refetches.
 */
export function useClusterLabels(
    datasetId: number,
    clusteringMethod: ClusteringViewMethod,
    enabled: boolean,
    version?: number,
    reducerId?: number | null
): UseClusterLabelsReturn {
    const active = enabled && clusteringMethod === 'hdbscan';
    const { data, isLoading } = useQuery({
        queryKey: ['cluster-labels', datasetId, version ?? 0, reducerId ?? null],
        queryFn: () => fetchClusterLabels(datasetId, reducerId),
        enabled: active,
        staleTime: 10 * 60 * 1000,
        retry: 1,
    });
    const clusterLabels = active && data ? data : EMPTY_LABELS;

    const hierarchyDepth = useMemo(() => {
        let max = -1;
        for (const l of clusterLabels) if (l.hierarchy_level > max) max = l.hierarchy_level;
        return max + 1;
    }, [clusterLabels]);

    return { clusterLabels, hierarchyDepth, isLoading: active && isLoading };
}

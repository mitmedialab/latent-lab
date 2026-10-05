import { describe, it, expect, beforeEach } from 'vitest';
import { useVisualizationDataStore } from '../useVisualizationDataStore';

const makePoint = (id: number) => ({
    id,
    object_id: id,
    x: id * 0.5,
    y: id * 0.3,
    title: `point-${id}`,
    group: 'test',
    dataset_id: 1,
    reducer_id: 1,
    cluster: null,
    cluster_topic: null,
    date: null,
    sisters: null,
    sister_points: [],
    centroid_point: null,
    hdbscan_cluster: null,
    kmeans_cluster_topic: null,
    hdbscan_cluster_topic: null,
});

describe('appendDataPoints', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
    });

    it('appends new points to the existing array', () => {
        const store = useVisualizationDataStore.getState();
        store.setDataPoints([makePoint(1), makePoint(2)]);
        store.appendDataPoints([makePoint(3)]);
        expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(3);
    });

    it('preserves all existing points when appending', () => {
        const store = useVisualizationDataStore.getState();
        store.setDataPoints([makePoint(1)]);
        store.appendDataPoints([makePoint(2)]);
        const ids = useVisualizationDataStore.getState().dataPoints.map((p) => p.id);
        expect(ids).toContain(1);
        expect(ids).toContain(2);
    });

    it('appending to empty store produces only the new points', () => {
        const store = useVisualizationDataStore.getState();
        store.appendDataPoints([makePoint(10), makePoint(11)]);
        expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(2);
    });
});

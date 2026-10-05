export default interface Data {
    id: number;
    group: string;
    object_id: number;
    x: number;
    y: number;
    dataset_id: number;
    reducer_id: number;
    date: string;
    title: string;
    sisters: number;
    cluster_topic?: string;
    cluster?: number;
    hdbscan_cluster?: number;
    kmeans_cluster_topic?: string;
    hdbscan_cluster_topic?: string;
    // True for a point synthesized from bounds.overview — a position (and,
    // when the server sent overview_clusters, a cluster record) standing in
    // for a point that has not streamed in yet. Never set on real rows.
    placeholder?: boolean;
}

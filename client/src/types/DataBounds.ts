// One distinct cluster record referenced by bounds.overview points — the
// same fields a streamed row carries (`cluster` is the k-means id on the
// wire), so an overview placeholder colours exactly like its real point.
export interface OverviewCluster {
    cluster: number | null;
    hdbscan_cluster: number | null;
    cluster_topic: string | null;
    kmeans_cluster_topic: string | null;
    hdbscan_cluster_topic: string | null;
}

export default interface DataBounds {
    x_min: number;
    x_max: number;
    y_min: number;
    y_max: number;
    centroid_x: number;
    centroid_y: number;
    // Median of all points — what the map is framed on at first paint. A
    // stale server omits it; fall back to the centroid.
    median_x?: number;
    median_y?: number;
    total: number;
    // First ~1000 points as [id, x, y] triples — or [id, x, y, c] with `c`
    // indexing `overview_clusters` — in the server-chosen streaming order.
    // Drawn as a synthetic overview cloud at first paint; replaced by id as
    // real points stream in (mergeOverview). Absent on a stale server →
    // treat as [].
    overview?: number[][];
    overview_clusters?: OverviewCluster[];
    // Ordering the overview uses — echoed back to /data?sort=stream as `key`
    // so streamed pages pair with the overview. "topic" = topic-first
    // stream_order (backfill complete); "id" = primary-key order (large
    // dataset, backfill still running in the background server-side).
    // Absent on a stale server → treat as "topic" (old behavior).
    stream_key?: 'topic' | 'id';
    // Highest stream_order when stream_key is "topic": the client plans
    // keyset ranges (after, until] over [0, stream_max] and fetches them
    // concurrently. null/absent → offset paging (v2 datasets, id order, or
    // a stale server).
    stream_max?: number | null;
}

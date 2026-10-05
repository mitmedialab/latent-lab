export default interface FormattedData {
    x: number;
    y: number;
    id: number;
    color: Uint8Array;
    dataset_id: number;
    group: string;
    // Timeline slider value: Object.date epoch-ms, the object_id in id
    // mode, or a custom field's mapped value (ADR-075). Not a date once a
    // custom field is selected — consumers that need real time read
    // `rawDate`.
    date: number;
    // Object.date as epoch-ms regardless of the timeline field; NaN when
    // the object is undated.
    rawDate?: number;
    title: string;
    cluster_topic?: string;
    cluster?: number;
    hdbscan_cluster?: number;
    kmeans_cluster_topic?: string;
    hdbscan_cluster_topic?: string;
    sizeScale?: number;
}

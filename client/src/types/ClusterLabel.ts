export default interface ClusterLabel {
    id: number;
    clustering_method: string;
    hierarchy_level: number;
    cluster_id: number;
    parent_label_id: number | null;
    label: string;
    member_count: number | null;
    centroid_x: number | null;
    centroid_y: number | null;
    member_object_ids: number[] | null;
}

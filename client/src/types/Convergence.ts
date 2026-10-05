// Response of GET /dataset/{id}/convergence (Convergence Lens).
// All coordinates are RAW reducer coordinates — the Visualization transforms
// them into world space with the same transformX/transformY as the points.

export interface ConvergenceItem {
    object_id: number;
    title: string | null;
    link: string | null;
}

// Per-side region statistics (addendum A2): always carries `count`; when a
// weight field is configured it adds `median_{field}` and `total_{field}`
// keys (e.g. median_trl, total_value_usd).
export type ConvergenceRegionStats = { count: number } & Record<
    string,
    number
>;

export interface ConvergenceRegion {
    id: number;
    score: number; // peak field value in the region, [0, 1]
    rank_score?: number; // ranking value under rank_by (== score by default)
    centroid: [number, number];
    cell_count: number;
    bbox: [number, number, number, number]; // [x0, y0, x1, y1]
    label: string;
    synthesis: string;
    items_a: ConvergenceItem[]; // nearest items from the primary dataset
    items_b: ConvergenceItem[]; // nearest items from the overlay dataset
    stats_a?: ConvergenceRegionStats;
    stats_b?: ConvergenceRegionStats;
}

export interface ConvergenceGrid {
    width: number;
    height: number;
    // Row-major field values in [0, 1], y ascending (row 0 = bounds ymin).
    values: number[];
}

interface ConvergenceResponse {
    primary_id: number;
    secondary_id: number;
    reducer_id: number;
    mode: 'convergence' | 'density' | 'gap';
    rank_by?: 'score' | 'value' | 'value_trl';
    missing_policy?: string;
    weights?: {
        a: Record<string, unknown> | null;
        b: Record<string, unknown> | null;
    };
    // e.g. preset degradation notes ("dataset X has no numeric 'trl' field").
    warnings?: string[];
    bounds: [number, number, number, number]; // [xmin, ymin, xmax, ymax]
    grid: ConvergenceGrid;
    regions: ConvergenceRegion[];
    computed_at: string;
    cache_key: string;
}

export default ConvergenceResponse;

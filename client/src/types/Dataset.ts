export interface DatasetSettings {
    rerun_umap_on_new_files?: boolean;
    clustering_method?: string;
    clustering_methods?: string[];
    topic_methods?: string[];
    include_images?: boolean;
    image_embedding_method?: string;
    context_enriched_captions?: boolean;
    // Recursive/hierarchical HDBSCAN sub-clustering knobs (top-down mode).
    // Editable per-dataset in the Settings drawer; applied on Reprocess.
    // 'auto' scales depth by dataset size; an integer forces the depth.
    topdown_hierarchy_depth?: string | number;
    // A parent cluster needs at least this many members before it will be
    // split into sub-clusters. Lower it to make smaller datasets sub-divide.
    topdown_min_subcluster_size?: number;
    // 'eom' (fewer, larger clusters) | 'leaf' (more, finer clusters).
    cluster_selection_method?: string;
    // ADR-064: read each text item's date from its leading YAML frontmatter
    // instead of the file mtime. A key ('issue_date'), a comma list, or
    // 'auto'. Empty/unset keeps the mtime behaviour.
    date_frontmatter_key?: string;
    // ADR-058
    code_chunking_method?: 'none' | 'author';
    // ADR-059: canonical (lowercase, leading-dot) extensions to skip
    // during ingest. Composed with deployment-wide SUPPORTED_EXTENSIONS.
    exclude_extensions?: string[];
    // ADR-068: "v2" routes the dataset through the redesigned engine
    // (job queue, pgvector). Absent/other = legacy pipeline.
    engine?: string;
    // ADR-075: metadata column mapped to the timeline slider. null/absent
    // = the built-in Object.date column. Persisted by the owner through
    // PATCH /dataset/{id}/settings; other viewers may switch session-only.
    timeline_field?: string | null;
    // Recorded by `make backfill-trajectory-alignment` so the sisters
    // Aligned view can label its axes with the reference population.
    trajectory_alignment?: {
        success_value?: string;
        unsupervised?: boolean;
        label_column?: string | null;
        spine_bins?: number;
        trajectory_count?: number;
        chunk_count?: number;
    };
}

export default interface Dataset {
    name: string;
    slug: string;
    // TODO: Remove once we fully migrate to owner_id
    email: string;
    owner_id: string;
    owner_email: string;
    created_at: string;
    id: number;
    description: string;
    public: boolean;
    status: string;
    data_type: string;
    // Local directory a live_folder dataset watches (server-side path).
    folder_path?: string | null;
    num_objects?: number;
    settings?: DatasetSettings;
    // URL-sourced live folder (ADR-052). Null on local-folder datasets.
    source_type?: string | null;
    source_url?: string | null;
    source_ref?: string | null;
    last_synced_at?: string | null;
    last_synced_sha?: string | null;
    sync_interval_seconds?: number | null;
    // ADR-059: owner-controlled pause for the live source. nullable on the
    // wire so a pre-migration row can come back null.
    sync_paused?: boolean | null;
}

// `GET /dataset/{id}/source` response shape — see app_server/main.py.
export interface LiveSourceInfo {
    dataset_id: number;
    source_type: string;
    source_url: string | null;
    source_ref: string | null;
    last_synced_at: string | null;
    last_synced_sha: string | null;
    sync_interval_seconds: number | null;
    // True if a per-dataset access token is configured. The plaintext
    // token itself is never returned by the server.
    has_auth_token: boolean;
    supports_webhooks: boolean;
    webhook_path: string | null;
    // ADR-059
    sync_paused: boolean;
    exclude_extensions: string[];
}

export interface DataTransformation {
    id: string;
    name: string;
    apply: (data: DataValue[]) => DataValue[];
    isReversible: boolean;
}

export type DataValue = Record<string, string | number | null>;

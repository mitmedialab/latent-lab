/**
 * Dataset Details (ADR-079): the choices that mapped a dataset, read off
 * the dataset record and its `settings` JSON and turned into labelled,
 * grouped rows for the Settings panel's expandable section.
 *
 * Pure: no React, no store. Every row is derived from a value that is
 * actually present on the record — a knob the deployment never stamped is
 * simply not listed, except for the four headline choices (engine, topic
 * mode, clustering, embedding model), which say "Deployment default" so
 * the section never reads as empty on an old dataset.
 *
 * Named apart from `DatasetDetails.tsx` (the component) on purpose: on a
 * case-insensitive filesystem (every default Mac) `./datasetDetails` and
 * `./DatasetDetails` are the same path, webpack tries `.tsx` before `.ts`
 * and the component's import resolved to itself. Keep the stems distinct;
 * `tests/test_case_insensitive_paths.py` refuses any case-only pair.
 */
import Dataset, { DatasetSettings } from '@/types/Dataset';

export interface DetailRow {
    label: string;
    /** A single value, or a list rendered as chips. */
    value: string | string[];
    /** Render in the mono face (URLs, refs, model ids). */
    mono?: boolean;
}

export interface DetailGroup {
    /** Stable key for React and tests. */
    key: string;
    title: string;
    rows: DetailRow[];
}

export interface DatasetDetailsOptions {
    /** Label of the `group` colouring on this brand ("Platform" on Mirror). */
    groupLabel?: string;
    /** Label of the built-in colouring when `default_color_by` is unset. */
    builtInColorBy?: string;
}

const DEPLOYMENT_DEFAULT = 'Deployment default';

const TOPIC_MODE_LABELS: Record<string, string> = {
    top_down: 'Top-down (cluster first, LLM-labelled)',
    bottom_up: 'Bottom-up (per-item extraction)',
};

const CLUSTERING_LABELS: Record<string, string> = {
    hdbscan: 'HDBSCAN (density, automatic k)',
    kmeans: 'K-means',
};

const SELECTION_LABELS: Record<string, string> = {
    eom: 'EOM (fewer, larger)',
    leaf: 'Leaf (more, finer)',
};

const IMAGE_METHOD_LABELS: Record<string, string> = {
    caption: 'Captioned, then embedded as text',
    vision: 'Embedded directly (vision model)',
};

// ADR-080: how a v2 item's vector weighs an embedded image chunk.
const IMAGE_ITEM_POLICY_LABELS: Record<string, string> = {
    blend: 'Blended with the text',
    image_only: 'Image only (the picture is the item)',
};

const SOURCE_TYPE_LABELS: Record<string, string> = {
    git: 'Git repository',
    gdrive: 'Google Drive folder',
    push: 'Push stream',
    folder: 'Server folder',
};

const DATA_TYPE_LABELS: Record<string, string> = {
    csv: 'Spreadsheet (CSV / Google Sheet)',
    folder: 'Folder upload',
    live_folder: 'Live folder',
};

const isSet = (v: unknown): boolean =>
    v !== undefined && v !== null && v !== '';

const yesNo = (v: unknown): string => (v ? 'Yes' : 'No');

const labelFor = (table: Record<string, string>, v: unknown): string => {
    const key = String(v);
    return table[key] ?? key;
};

const listOrSingle = (
    list: unknown,
    single: unknown,
    table: Record<string, string>
): string | string[] | null => {
    if (Array.isArray(list) && list.length > 0) {
        const labels = list.map((v) => labelFor(table, v));
        // One method reads as a value; several read as chips.
        return labels.length === 1 ? labels[0] : labels;
    }
    if (isSet(single)) return labelFor(table, single);
    return null;
};

const titleCase = (s: string): string =>
    s.length ? s[0].toUpperCase() + s.slice(1) : s;

export function describeSourceType(
    dataset: Pick<Dataset, 'data_type' | 'source_type'>
): string {
    const dt = dataset.data_type || '';
    if (dt === 'live_folder' && dataset.source_type) {
        return `Live URL · ${labelFor(SOURCE_TYPE_LABELS, dataset.source_type)}`;
    }
    return (
        DATA_TYPE_LABELS[dt] ??
        (dt ? titleCase(dt.replace(/_/g, ' ')) : 'Unknown')
    );
}

export function describeEngine(settings: DatasetSettings): string {
    return settings.engine === 'v2'
        ? 'v2 engine (job queue, pgvector)'
        : 'Legacy pipeline (12 steps)';
}

export function describeDefaultColorBy(
    value: string | null | undefined,
    opts: DatasetDetailsOptions = {}
): string {
    const groupLabel = opts.groupLabel ?? 'Group';
    const builtIn = opts.builtInColorBy ?? 'cluster';
    const name = (value ?? '').trim() || builtIn;
    if (name === 'cluster') return 'Cluster';
    if (name === 'group') return groupLabel;
    return name;
}

/**
 * Build the grouped rows. Groups with no rows are dropped, so a plain CSV
 * dataset shows Source · Models · Topics & clusters · Viewing defaults and
 * nothing about images or live-source ingest.
 */
export function buildDatasetDetails(
    dataset: Dataset,
    settings: DatasetSettings = {},
    opts: DatasetDetailsOptions = {}
): DetailGroup[] {
    const s = settings || {};
    const groups: DetailGroup[] = [];

    // --- Source ------------------------------------------------------
    const source: DetailRow[] = [
        { label: 'Type', value: describeSourceType(dataset) },
        { label: 'Engine', value: describeEngine(s) },
    ];
    if (isSet(dataset.source_url)) {
        source.push({
            label: 'URL',
            value: String(dataset.source_url),
            mono: true,
        });
    }
    if (isSet(dataset.source_ref)) {
        source.push({
            label: 'Ref',
            value: String(dataset.source_ref),
            mono: true,
        });
    }
    if (isSet(dataset.folder_path)) {
        source.push({
            label: 'Folder',
            value: String(dataset.folder_path),
            mono: true,
        });
    }
    if (typeof dataset.num_objects === 'number') {
        source.push({
            label: 'Items',
            value: dataset.num_objects.toLocaleString('en-US'),
        });
    }
    if (dataset.data_type === 'live_folder') {
        if (isSet(dataset.sync_interval_seconds)) {
            source.push({
                label: 'Sync every',
                value: `${dataset.sync_interval_seconds}s`,
            });
        }
        if (dataset.sync_paused) {
            source.push({ label: 'Syncing', value: 'Paused' });
        }
    }
    groups.push({ key: 'source', title: 'Source', rows: source });

    // --- Models --------------------------------------------------------
    const models: DetailRow[] = [];
    if (s.embedding_provided) {
        models.push({ label: 'Embeddings', value: 'Provided by the source' });
    } else {
        const pair = [s.embedding_provider, s.embedding_model].filter(isSet);
        models.push({
            label: 'Embedding model',
            value: pair.length ? pair.join(' / ') : DEPLOYMENT_DEFAULT,
            mono: pair.length > 0,
        });
    }
    if (isSet(s.embedding_dimensions)) {
        models.push({
            label: 'Dimensions',
            value: String(s.embedding_dimensions),
        });
    }
    const chat = [s.chat_provider, s.chat_model].filter(isSet);
    if (chat.length) {
        models.push({
            label: 'Chat model',
            value: chat.join(' / '),
            mono: true,
        });
    }
    if (isSet(s.vision_embedding_model)) {
        models.push({
            label: 'Vision embedding',
            value: String(s.vision_embedding_model),
            mono: true,
        });
    }
    if (isSet(s.vlm_model)) {
        models.push({
            label: 'Vision-language model',
            value: String(s.vlm_model),
            mono: true,
        });
    }
    groups.push({ key: 'models', title: 'Models', rows: models });

    // --- Topics & clusters -------------------------------------------
    const topics: DetailRow[] = [];
    topics.push({
        label: 'Topic mode',
        value:
            listOrSingle(s.topic_methods, s.topic_mode, TOPIC_MODE_LABELS) ??
            DEPLOYMENT_DEFAULT,
    });
    topics.push({
        label: 'Clustering',
        value:
            listOrSingle(
                s.clustering_methods,
                s.clustering_method,
                CLUSTERING_LABELS
            ) ?? DEPLOYMENT_DEFAULT,
    });
    const usesKmeans =
        (Array.isArray(s.clustering_methods) &&
            s.clustering_methods.includes('kmeans')) ||
        s.clustering_method === 'kmeans';
    if (usesKmeans && isSet(s.kmeans_k)) {
        topics.push({
            label: 'K-means k',
            value: String(s.kmeans_k) === 'auto' ? 'Auto' : String(s.kmeans_k),
        });
    }
    const usesHdbscan =
        (Array.isArray(s.clustering_methods) &&
            s.clustering_methods.includes('hdbscan')) ||
        s.clustering_method === 'hdbscan';
    if (usesHdbscan) {
        if (isSet(s.hdbscan_min_cluster_size_pct)) {
            topics.push({
                label: 'Min cluster size',
                value: `${s.hdbscan_min_cluster_size_pct}% of items`,
            });
        }
        if (isSet(s.hdbscan_min_samples)) {
            topics.push({
                label: 'Min samples',
                value: String(s.hdbscan_min_samples),
            });
        }
        if (isSet(s.cluster_selection_method)) {
            topics.push({
                label: 'Selection',
                value: labelFor(SELECTION_LABELS, s.cluster_selection_method),
            });
        }
        if (isSet(s.topdown_hierarchy_depth)) {
            const d = String(s.topdown_hierarchy_depth);
            topics.push({
                label: 'Hierarchy depth',
                value: d === 'auto' ? 'Auto (by size)' : `${d} levels`,
            });
        }
        if (isSet(s.topdown_min_subcluster_size)) {
            topics.push({
                label: 'Min sub-cluster',
                value: `${s.topdown_min_subcluster_size} items`,
            });
        }
    }
    if (isSet(s.topdown_sample_size)) {
        topics.push({
            label: 'Label sample',
            value: `${s.topdown_sample_size} items per cluster`,
        });
    }
    if (s.concept_seeding_enabled) {
        topics.push({
            label: 'Concept seeding',
            value: isSet(s.concept_seeding_count)
                ? `On · ${s.concept_seeding_count} concepts`
                : 'On',
        });
    }
    groups.push({ key: 'topics', title: 'Topics & clusters', rows: topics });

    // --- Images --------------------------------------------------------
    const images: DetailRow[] = [];
    if (isSet(s.include_images)) {
        images.push({
            label: 'Include images',
            value: yesNo(s.include_images),
        });
    }
    if (s.include_images && isSet(s.image_embedding_method)) {
        images.push({
            label: 'Image method',
            value: labelFor(IMAGE_METHOD_LABELS, s.image_embedding_method),
        });
    }
    if (s.include_images && isSet(s.context_enriched_captions)) {
        images.push({
            label: 'Context captions',
            value: yesNo(s.context_enriched_captions),
        });
    }
    if (s.include_images !== false && isSet(s.image_item_policy)) {
        images.push({
            label: 'Item vector',
            value: labelFor(IMAGE_ITEM_POLICY_LABELS, s.image_item_policy),
        });
    }
    groups.push({ key: 'images', title: 'Images', rows: images });

    // --- Ingest --------------------------------------------------------
    const ingest: DetailRow[] = [];
    if (s.code_chunking_method === 'author') {
        ingest.push({
            label: 'Code chunking',
            value: isSet(s.code_chunking_min_region_lines)
                ? `By author · regions ≥ ${s.code_chunking_min_region_lines} lines`
                : 'By author',
        });
    }
    const isFolderLike =
        dataset.data_type === 'folder' || dataset.data_type === 'live_folder';
    if (isFolderLike && isSet(s.date_frontmatter_key)) {
        const key = String(s.date_frontmatter_key).trim();
        const lower = key.toLowerCase();
        ingest.push({
            label: 'Article dates',
            value:
                lower === 'auto'
                    ? 'Frontmatter (automatic keys)'
                    : lower === 'off' || lower === 'none' || lower === 'mtime'
                      ? 'File modification date'
                      : `Frontmatter key · ${key}`,
        });
    }
    if (
        Array.isArray(s.exclude_extensions) &&
        s.exclude_extensions.length > 0
    ) {
        ingest.push({
            label: 'Excluded',
            value: s.exclude_extensions.map(String),
        });
    }
    if (isSet(s.gdrive_export_native)) {
        ingest.push({
            label: 'Native Google files',
            value: s.gdrive_export_native ? 'Exported' : 'Skipped',
        });
    }
    if (
        dataset.data_type === 'live_folder' &&
        isSet(s.rerun_umap_on_new_files)
    ) {
        ingest.push({
            label: 'New files',
            value: s.rerun_umap_on_new_files
                ? 'Full UMAP retrain'
                : 'Projected onto the layout',
        });
    }
    groups.push({ key: 'ingest', title: 'Ingest', rows: ingest });

    // --- Viewing defaults ---------------------------------------------
    const viewing: DetailRow[] = [
        {
            label: 'Timeline',
            value: isSet(s.timeline_field)
                ? String(s.timeline_field)
                : 'Built-in date',
        },
        {
            label: 'Colouring',
            value: describeDefaultColorBy(s.default_color_by, opts),
        },
    ];
    if (isSet(s.auto_promote)) {
        viewing.push({
            label: 'New layouts',
            value: s.auto_promote
                ? 'Promoted automatically'
                : 'Promoted by the owner',
        });
    }
    groups.push({ key: 'viewing', title: 'Viewing defaults', rows: viewing });

    return groups.filter((g) => g.rows.length > 0);
}

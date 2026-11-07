import { describe, it, expect } from 'vitest';

import Dataset from '@/types/Dataset';
import {
    buildDatasetDetails,
    describeDefaultColorBy,
    describeEngine,
    describeSourceType,
} from '../datasetDetailsRows';

const base = {
    id: 42,
    name: 'Papers',
    slug: 'papers',
    email: '',
    owner_id: '7',
    owner_email: '',
    created_at: '2026-01-01T00:00:00Z',
    description: '',
    public: true,
    status: 'completed',
    data_type: 'csv',
} as Dataset;

const rows = (groups: ReturnType<typeof buildDatasetDetails>, key: string) =>
    Object.fromEntries(
        (groups.find((g) => g.key === key)?.rows ?? []).map((r) => [
            r.label,
            r.value,
        ])
    );

describe('buildDatasetDetails (ADR-079)', () => {
    it('a plain CSV with no stamped settings still reads as a dataset', () => {
        const groups = buildDatasetDetails(base, {});
        expect(groups.map((g) => g.key)).toEqual([
            'source',
            'models',
            'topics',
            'viewing',
        ]);
        expect(rows(groups, 'source')).toEqual({
            Type: 'Spreadsheet (CSV / Google Sheet)',
            Engine: 'Legacy pipeline (12 steps)',
        });
        expect(rows(groups, 'models')).toEqual({
            'Embedding model': 'Deployment default',
        });
        expect(rows(groups, 'topics')).toEqual({
            'Topic mode': 'Deployment default',
            Clustering: 'Deployment default',
        });
        expect(rows(groups, 'viewing')).toEqual({
            Timeline: 'Built-in date',
            Colouring: 'Cluster',
        });
    });

    it('labels the pipeline snapshot in plain words', () => {
        const groups = buildDatasetDetails(
            { ...base, num_objects: 12345 },
            {
                engine: 'v2',
                embedding_provider: 'openai',
                embedding_model: 'text-embedding-3-small',
                embedding_dimensions: 1536,
                chat_model: 'gpt-4o-mini',
                topic_methods: ['top_down', 'bottom_up'],
                clustering_methods: ['hdbscan', 'kmeans'],
                kmeans_k: 'auto',
                hdbscan_min_cluster_size_pct: 5,
                hdbscan_min_samples: 5,
                cluster_selection_method: 'leaf',
                topdown_hierarchy_depth: 'auto',
                topdown_min_subcluster_size: 20,
                topdown_sample_size: 10,
                concept_seeding_enabled: true,
                concept_seeding_count: 12,
                include_images: true,
                image_embedding_method: 'vision',
                context_enriched_captions: false,
                image_item_policy: 'image_only',
                timeline_field: 'year',
                default_color_by: 'region',
                auto_promote: false,
            }
        );
        expect(groups.map((g) => g.key)).toEqual([
            'source',
            'models',
            'topics',
            'images',
            'viewing',
        ]);
        expect(rows(groups, 'source')).toMatchObject({
            Engine: 'v2 engine (job queue, pgvector)',
            Items: '12,345',
        });
        expect(rows(groups, 'models')).toEqual({
            'Embedding model': 'openai / text-embedding-3-small',
            Dimensions: '1536',
            'Chat model': 'gpt-4o-mini',
        });
        expect(rows(groups, 'topics')).toEqual({
            'Topic mode': [
                'Top-down (cluster first, LLM-labelled)',
                'Bottom-up (per-item extraction)',
            ],
            Clustering: ['HDBSCAN (density, automatic k)', 'K-means'],
            'K-means k': 'Auto',
            'Min cluster size': '5% of items',
            'Min samples': '5',
            Selection: 'Leaf (more, finer)',
            'Hierarchy depth': 'Auto (by size)',
            'Min sub-cluster': '20 items',
            'Label sample': '10 items per cluster',
            'Concept seeding': 'On · 12 concepts',
        });
        expect(rows(groups, 'images')).toEqual({
            'Include images': 'Yes',
            'Image method': 'Embedded directly (vision model)',
            'Context captions': 'No',
            'Item vector': 'Image only (the picture is the item)',
        });
        expect(rows(groups, 'viewing')).toEqual({
            Timeline: 'year',
            Colouring: 'region',
            'New layouts': 'Promoted by the owner',
        });
    });

    it('hides the HDBSCAN and k-means knobs when that method did not run', () => {
        const groups = buildDatasetDetails(base, {
            clustering_methods: ['kmeans'],
            kmeans_k: '12',
            hdbscan_min_cluster_size_pct: 5,
            cluster_selection_method: 'eom',
        });
        expect(rows(groups, 'topics')).toEqual({
            'Topic mode': 'Deployment default',
            Clustering: 'K-means',
            'K-means k': '12',
        });
    });

    it('describes a live git source with its ingest filters', () => {
        const groups = buildDatasetDetails(
            {
                ...base,
                data_type: 'live_folder',
                source_type: 'git',
                source_url: 'https://github.com/org/repo',
                source_ref: 'main',
                sync_interval_seconds: 300,
                sync_paused: true,
            },
            {
                code_chunking_method: 'author',
                code_chunking_min_region_lines: 5,
                date_frontmatter_key: 'issue_date',
                exclude_extensions: ['.json', '.lock'],
                rerun_umap_on_new_files: false,
            }
        );
        expect(rows(groups, 'source')).toEqual({
            Type: 'Live URL · Git repository',
            Engine: 'Legacy pipeline (12 steps)',
            URL: 'https://github.com/org/repo',
            Ref: 'main',
            'Sync every': '300s',
            Syncing: 'Paused',
        });
        expect(rows(groups, 'ingest')).toEqual({
            'Code chunking': 'By author · regions ≥ 5 lines',
            'Article dates': 'Frontmatter key · issue_date',
            Excluded: ['.json', '.lock'],
            'New files': 'Projected onto the layout',
        });
        const url = groups
            .find((g) => g.key === 'source')!
            .rows.find((r) => r.label === 'URL')!;
        expect(url.mono).toBe(true);
    });

    it('a provided-vector push stream says so instead of naming a model', () => {
        const groups = buildDatasetDetails(base, {
            embedding_provided: true,
            embedding_dimensions: 768,
        });
        expect(rows(groups, 'models')).toEqual({
            Embeddings: 'Provided by the source',
            Dimensions: '768',
        });
    });

    it('article dates: auto and off read as what they do', () => {
        const folder = { ...base, data_type: 'folder' };
        expect(
            rows(
                buildDatasetDetails(folder, { date_frontmatter_key: 'auto' }),
                'ingest'
            )
        ).toEqual({
            'Article dates': 'Frontmatter (automatic keys)',
        });
        expect(
            rows(
                buildDatasetDetails(folder, { date_frontmatter_key: 'off' }),
                'ingest'
            )
        ).toEqual({
            'Article dates': 'File modification date',
        });
        // Not a folder: the key is irrelevant and not shown.
        expect(
            buildDatasetDetails(base, { date_frontmatter_key: 'auto' }).some(
                (g) => g.key === 'ingest'
            )
        ).toBe(false);
    });
});

describe('describe* helpers', () => {
    it('source types', () => {
        expect(describeSourceType({ data_type: 'folder' })).toBe(
            'Folder upload'
        );
        expect(describeSourceType({ data_type: 'live_folder' })).toBe(
            'Live folder'
        );
        expect(
            describeSourceType({
                data_type: 'live_folder',
                source_type: 'gdrive',
            })
        ).toBe('Live URL · Google Drive folder');
        expect(describeSourceType({ data_type: 'something_new' })).toBe(
            'Something new'
        );
        expect(describeSourceType({ data_type: '' })).toBe('Unknown');
    });

    it('engine and colouring, including the brand label and built-in', () => {
        expect(describeEngine({ engine: 'v2' })).toContain('v2');
        expect(describeEngine({})).toContain('Legacy');
        expect(describeDefaultColorBy(undefined)).toBe('Cluster');
        expect(
            describeDefaultColorBy(null, {
                builtInColorBy: 'group',
                groupLabel: 'Platform',
            })
        ).toBe('Platform');
        expect(describeDefaultColorBy('group')).toBe('Group');
        expect(describeDefaultColorBy('year')).toBe('year');
    });
});

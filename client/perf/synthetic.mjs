// Deterministic synthetic dataset for the map performance harness.
//
// Shapes mirror what the app server returns for a processed dataset
// (see app_server/main.py: /dataset/slug/{slug}, /data, /data/bounds,
// /topics, /metadata, /dataset/{id}/cluster-labels) so the real page
// component can be mounted against it unchanged. Plain ESM with no
// dependencies so both the Node-side mock API (run.mjs) and vitest can
// import it.

export function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

// Box–Muller, one normal per call.
function gaussian(rng) {
    let u = 0;
    let v = 0;
    while (u === 0) u = rng();
    while (v === 0) v = rng();
    return Math.sqrt(-2.0 * Math.log(u)) * Math.cos(2.0 * Math.PI * v);
}

const ADJECTIVES = [
    'offshore', 'floating', 'vertical-axis', 'direct-drive', 'variable-pitch',
    'segmented', 'lightweight', 'composite', 'hybrid', 'modular', 'adaptive',
    'self-erecting', 'ducted', 'tethered', 'airborne', 'low-noise',
];
const NOUNS = [
    'rotor blade', 'nacelle', 'gearbox', 'yaw system', 'tower section',
    'pitch bearing', 'generator', 'blade root', 'hub assembly', 'brake system',
    'control unit', 'foundation', 'power converter', 'de-icing system',
    'lightning receptor', 'cooling circuit',
];
const PURPOSES = [
    'reducing fatigue loads', 'improving energy capture', 'grid stabilisation',
    'cold climate operation', 'condition monitoring', 'noise reduction',
    'wake steering', 'transport and assembly', 'lifetime extension',
    'bird strike mitigation',
];

export const DEFAULT_SLUG = 'synthetic-wind-turbine-patents-120k';

export function buildSyntheticDataset({
    n = 120000,
    clusters = 40,
    seed = 42,
    datasetId = 1,
    slug = DEFAULT_SLUG,
} = {}) {
    const rng = mulberry32(seed);

    // Cluster centres on a jittered grid so clusters are separable but
    // overlap at the edges, like a UMAP layout.
    const centres = [];
    const side = Math.ceil(Math.sqrt(clusters));
    for (let c = 0; c < clusters; c++) {
        const gx = c % side;
        const gy = Math.floor(c / side);
        centres.push({
            x: (gx - side / 2) * 3.2 + (rng() - 0.5) * 1.6,
            y: (gy - side / 2) * 3.2 + (rng() - 0.5) * 1.6,
            sigma: 0.45 + rng() * 0.5,
            label: `${ADJECTIVES[c % ADJECTIVES.length]} ${NOUNS[(c * 7) % NOUNS.length]}`,
        });
    }

    const rows = [];
    const firstId = 1000;
    const t0 = Date.UTC(2004, 0, 1);
    const span = Date.UTC(2024, 0, 1) - t0;
    let sisterGroup = 0;
    let sisterLeft = 0;
    let currentSister = null;
    for (let i = 0; i < n; i++) {
        const noise = rng() < 0.03;
        const c = Math.floor(rng() * clusters);
        const centre = centres[c];
        const x = noise
            ? (rng() - 0.5) * side * 3.6
            : centre.x + gaussian(rng) * centre.sigma;
        const y = noise
            ? (rng() - 0.5) * side * 3.6
            : centre.y + gaussian(rng) * centre.sigma;

        // A third of the rows are chunks of a multi-chunk document.
        if (sisterLeft === 0 && rng() < 0.15) {
            sisterGroup += 1;
            sisterLeft = 2 + Math.floor(rng() * 3);
            currentSister = sisterGroup;
        }
        let sisters = null;
        if (sisterLeft > 0) {
            sisters = currentSister;
            sisterLeft -= 1;
        }

        const date = new Date(t0 + rng() * span).toISOString().slice(0, 10);
        const id = firstId + i;
        const title =
            `${ADJECTIVES[Math.floor(rng() * ADJECTIVES.length)]} ` +
            `${NOUNS[Math.floor(rng() * NOUNS.length)]} for ` +
            `${PURPOSES[Math.floor(rng() * PURPOSES.length)]} #${id}`;
        rows.push({
            id,
            object_id: id,
            x: Number(x.toFixed(5)),
            y: Number(y.toFixed(5)),
            dataset_id: datasetId,
            reducer_id: 1,
            group: 'patents',
            title,
            date,
            sisters,
            cluster: c,
            cluster_topic: centre.label,
            hdbscan_cluster: noise ? -1 : c,
            hdbscan_cluster_topic: noise ? null : centre.label,
            kmeans_cluster_topic: centre.label,
        });
    }

    // Bounds + overview (first 1000 rows), as /data/bounds reports them.
    let xMin = Infinity;
    let xMax = -Infinity;
    let yMin = Infinity;
    let yMax = -Infinity;
    let sx = 0;
    let sy = 0;
    for (const r of rows) {
        if (r.x < xMin) xMin = r.x;
        if (r.x > xMax) xMax = r.x;
        if (r.y < yMin) yMin = r.y;
        if (r.y > yMax) yMax = r.y;
        sx += r.x;
        sy += r.y;
    }
    // Overview as the server sends it now: [id, x, y, c] with c indexing
    // distinct cluster records; median centre; stream_max so the client
    // walks keyset ranges (the mock serves after/until like the server).
    const clusterIndex = new Map();
    const overviewClusters = [];
    const overview = rows.slice(0, 1000).map((r) => {
        const sig = `${r.cluster}|${r.hdbscan_cluster}|${r.cluster_topic}|${r.kmeans_cluster_topic}|${r.hdbscan_cluster_topic}`;
        let c = clusterIndex.get(sig);
        if (c === undefined) {
            c = overviewClusters.length;
            clusterIndex.set(sig, c);
            overviewClusters.push({
                cluster: r.cluster,
                hdbscan_cluster: r.hdbscan_cluster,
                cluster_topic: r.cluster_topic,
                kmeans_cluster_topic: r.kmeans_cluster_topic,
                hdbscan_cluster_topic: r.hdbscan_cluster_topic,
            });
        }
        return [r.id, r.x, r.y, c];
    });
    const median = (vals) => {
        const s = vals.slice().sort((a, b) => a - b);
        const m = Math.floor(s.length / 2);
        return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
    };
    const bounds = {
        x_min: xMin,
        x_max: xMax,
        y_min: yMin,
        y_max: yMax,
        centroid_x: sx / n,
        centroid_y: sy / n,
        median_x: median(rows.map((r) => r.x)),
        median_y: median(rows.map((r) => r.y)),
        total: n,
        overview,
        overview_clusters: overviewClusters,
        stream_key: 'topic',
        stream_max: n,
    };

    // Hierarchical cluster labels: level 0 = one per cluster, level 1 =
    // four quadrant sub-clusters per cluster (what the HDBSCAN top-down
    // hierarchy produces), with exact member ids.
    const membersByCluster = Array.from({ length: clusters }, () => []);
    for (const r of rows) {
        if (r.hdbscan_cluster >= 0) membersByCluster[r.hdbscan_cluster].push(r);
    }
    const clusterLabels = [];
    let labelId = 1;
    for (let c = 0; c < clusters; c++) {
        const members = membersByCluster[c];
        const cx = members.reduce((s, r) => s + r.x, 0) / Math.max(members.length, 1);
        const cy = members.reduce((s, r) => s + r.y, 0) / Math.max(members.length, 1);
        const parentId = labelId++;
        clusterLabels.push({
            id: parentId,
            clustering_method: 'hdbscan',
            hierarchy_level: 0,
            cluster_id: c,
            parent_label_id: null,
            label: centres[c].label,
            member_count: members.length,
            centroid_x: cx,
            centroid_y: cy,
            member_object_ids: members.map((r) => r.object_id),
        });
        const quadrants = [[], [], [], []];
        for (const r of members) {
            const q = (r.x >= cx ? 1 : 0) + (r.y >= cy ? 2 : 0);
            quadrants[q].push(r);
        }
        quadrants.forEach((qm, q) => {
            if (qm.length < 5) return;
            clusterLabels.push({
                id: labelId++,
                clustering_method: 'hdbscan',
                hierarchy_level: 1,
                cluster_id: c * 4 + q,
                parent_label_id: parentId,
                label: `${centres[c].label} / ${PURPOSES[(c + q) % PURPOSES.length]}`,
                member_count: qm.length,
                centroid_x: qm.reduce((s, r) => s + r.x, 0) / qm.length,
                centroid_y: qm.reduce((s, r) => s + r.y, 0) / qm.length,
                member_object_ids: qm.map((r) => r.object_id),
            });
        });
    }

    // Topic rows (both labelling methods present so either toggle has data).
    const topics = [];
    let topicId = 1;
    for (let c = 0; c < clusters; c++) {
        const l = clusterLabels[c * 1];
        topics.push({
            id: topicId,
            topic_id: topicId,
            dataset_id: datasetId,
            reducer_id: 1,
            text: centres[c].label,
            x: centres[c].x,
            y: centres[c].y,
            ranking: c,
            start: '2004-01-01',
            end: '2023-12-31',
            extraction_method: 'top_down',
        });
        topicId += 1;
        void l;
    }
    for (let k = 0; k < 120; k++) {
        const c = k % clusters;
        topics.push({
            id: topicId,
            topic_id: topicId,
            dataset_id: datasetId,
            reducer_id: 1,
            text: `${PURPOSES[k % PURPOSES.length]} ${k}`,
            x: centres[c].x + (rng() - 0.5) * 1.5,
            y: centres[c].y + (rng() - 0.5) * 1.5,
            ranking: clusters + k,
            start: '2004-01-01',
            end: '2023-12-31',
            extraction_method: 'bottom_up',
        });
        topicId += 1;
    }

    // Metadata fields, in the /metadata shape (per-object values).
    const assignees = Array.from({ length: 60 }, (_, i) => `Assignee ${i + 1}`);
    const sections = ['F03D', 'H02K', 'B29C', 'F16C', 'H02J', 'B66C', 'G01M', 'F03B'];
    const metadata = [
        {
            name: 'assignee',
            is_numeric: false,
            is_categorical: true,
            unique_values: assignees,
            values: rows.map((r) => ({
                object_id: r.object_id,
                value: assignees[(r.object_id * 7 + r.cluster) % assignees.length],
            })),
        },
        {
            name: 'filing_year',
            is_numeric: true,
            is_categorical: false,
            min: 2004,
            max: 2023,
            values: rows.map((r) => ({
                object_id: r.object_id,
                value: Number(r.date.slice(0, 4)),
            })),
        },
        {
            name: 'cpc_section',
            is_numeric: false,
            is_categorical: true,
            unique_values: sections,
            values: rows.map((r) => ({
                object_id: r.object_id,
                value: sections[r.cluster % sections.length],
            })),
        },
    ];

    const dataset = {
        id: datasetId,
        name: 'Synthetic wind turbine patents (120k)',
        slug,
        email: 'perf@example.com',
        owner_id: 'perf',
        owner_email: 'perf@example.com',
        created_at: '2026-01-01T00:00:00Z',
        description: 'Deterministic synthetic fixture for the map perf harness',
        public: true,
        status: 'completed',
        data_type: 'csv',
        num_objects: n,
        settings: { clustering_method: 'hdbscan', topic_mode: 'top_down' },
        source_type: null,
        source_url: null,
        sync_paused: false,
    };

    return { dataset, bounds, rows, topics, clusterLabels, metadata };
}

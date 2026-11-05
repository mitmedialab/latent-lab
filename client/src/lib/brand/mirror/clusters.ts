/**
 * Algorithmic Mirror map: clusters as the HUD and the map labels see them
 * (mirror-design/mirror-map.html). Pure functions over the loaded points,
 * shared by components/brand/mirror/MapHud and the Mirror branch of
 * components/Visualization so both agree on keys, counts and names.
 */

export const PLATFORM_NAMES = ['YouTube', 'TikTok', 'Netflix'] as const;
export type PlatformName = (typeof PLATFORM_NAMES)[number];

export const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** The fields of a point the cluster helpers read (Data and FormattedData both fit). */
export interface ClusterPoint {
    group?: string;
    cluster?: number;
    cluster_topic?: string;
    hdbscan_cluster_topic?: string;
    kmeans_cluster_topic?: string;
}

/**
 * The cluster a point belongs to: its generated topic label, else the
 * cluster id. Undefined = no cluster (never counted, never labelled).
 */
export function clusterKeyOf(p: ClusterPoint): string | undefined {
    const t = p.cluster_topic || p.hdbscan_cluster_topic || p.kmeans_cluster_topic;
    if (t && t !== 'noise') return t;
    if (p.cluster !== undefined && p.cluster !== null && p.cluster >= 0) return `cluster ${p.cluster}`;
    return undefined;
}

/** Display name: the server's de-duplication suffix " (93)" dropped. */
export function clusterName(key: string): string {
    return key.replace(/ \(\d+\)$/, '');
}

export const capFirst = (s: string): string => s.replace(/^./, (m) => m.toUpperCase());

/** 0 / 1 / 2 for the three platforms, -1 for anything else. */
export function platformIndex(group: string | undefined): number {
    return group ? (PLATFORM_NAMES as readonly string[]).indexOf(group) : -1;
}

export const fmt = (n: number): string => n.toLocaleString('en-US');

export function monthLabel(ms: number, utc = false): string {
    const d = new Date(ms);
    return `${MONTHS[utc ? d.getUTCMonth() : d.getMonth()]} ${utc ? d.getUTCFullYear() : d.getFullYear()}`;
}

export function dayLabel(ms: number, utc = false): string {
    const d = new Date(ms);
    return `${utc ? d.getUTCDate() : d.getDate()} ${monthLabel(ms, utc)}`;
}

/** Ask-box words that never name a cluster (the mock's STOP list). */
const STOP = new Set(
    'what when where which who why how do does did i me my mine most much many often the a an and or of on in to is are was were watch watched watching videos video about any have has show tell'.split(
        ' '
    )
);
const norm = (s: string) => s.toLowerCase().replace(/[-’']/g, '').replace(/[^a-z0-9 ]/g, ' ');
const stem = (t: string) => t.replace(/(ies)$/, 'y').replace(/s$/, '');

/** Cluster keys whose name contains a content word of `query`. */
export function matchClusters(query: string, keys: Iterable<string>): Set<string> {
    const toks = norm(query)
        .split(/\s+/)
        .filter((t) => t.length > 2 && !STOP.has(t))
        .map(stem);
    const out = new Set<string>();
    if (!toks.length) return out;
    for (const k of Array.from(keys)) {
        const l = norm(k);
        if (toks.some((t) => l.includes(t))) out.add(k);
    }
    return out;
}

export interface ClusterSummary {
    key: string;
    name: string;
    /** Visible members (platforms on, inside the time range). */
    count: number;
    /** Visible members per platform: YouTube, TikTok, Netflix. */
    mix: [number, number, number];
    /** Mean position of ALL members (raw layout coordinates). */
    x: number;
    y: number;
}

export interface MirrorOverview {
    /** Visible points. */
    shown: number;
    /** Every point with a platform (on or off), inside the time range. */
    platformCounts: [number, number, number];
    /** Clusters with at least one visible member, biggest first. */
    clusters: ClusterSummary[];
    /** Every cluster (also the empty ones), by key. */
    byKey: Map<string, ClusterSummary>;
}

/**
 * One pass over the points. `inRange(i)` says whether point i is inside the
 * time range; `hidden(i)` whether its platform is switched off.
 */
export function summarize<P extends ClusterPoint & { x: number; y: number }>(
    points: readonly P[],
    inRange: (i: number) => boolean,
    hidden: (i: number) => boolean
): MirrorOverview {
    const byKey = new Map<string, ClusterSummary & { sx: number; sy: number; n: number }>();
    const platformCounts: [number, number, number] = [0, 0, 0];
    let shown = 0;
    for (let i = 0; i < points.length; i++) {
        const p = points[i];
        const key = clusterKeyOf(p);
        let c = key ? byKey.get(key) : undefined;
        if (key && !c) {
            c = { key, name: clusterName(key), count: 0, mix: [0, 0, 0], x: 0, y: 0, sx: 0, sy: 0, n: 0 };
            byKey.set(key, c);
        }
        if (c) {
            c.sx += p.x;
            c.sy += p.y;
            c.n++;
        }
        if (!inRange(i)) continue;
        const pi = platformIndex(p.group);
        if (pi >= 0) platformCounts[pi]++;
        if (hidden(i)) continue;
        shown++;
        if (c) {
            c.count++;
            if (pi >= 0) c.mix[pi]++;
        }
    }
    const out = new Map<string, ClusterSummary>();
    for (const c of Array.from(byKey.values())) {
        out.set(c.key, { key: c.key, name: c.name, count: c.count, mix: c.mix, x: c.sx / c.n, y: c.sy / c.n });
    }
    const clusters = Array.from(out.values())
        .filter((c) => c.count > 0)
        .sort((a, b) => b.count - a.count);
    return { shown, platformCounts, clusters, byKey: out };
}

/** The nearest other visible clusters by layout distance. */
export function nearbyClusters(overview: MirrorOverview, key: string, n = 5): ClusterSummary[] {
    const c = overview.byKey.get(key);
    if (!c) return [];
    return overview.clusters
        .filter((o) => o.key !== key)
        .map((o) => [o, Math.hypot(o.x - c.x, o.y - c.y)] as const)
        .sort((a, b) => a[1] - b[1])
        .slice(0, n)
        .map(([o]) => o);
}

/** Share of what is shown, the mock's "<1" for tiny clusters. */
export function sharePct(n: number, of: number): string {
    if (!of) return '0';
    const pc = (n / of) * 100;
    return pc < 1 ? '<1' : String(Math.round(pc));
}

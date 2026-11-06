/**
 * Algorithmic Mirror illustration primitives (ADR-074) — a port of the
 * handoff's `am-system.jsx` point cloud and KDE contours, for ILLUSTRATIONS
 * (the landing hero, the upload preview). On the map, the engine draws the
 * real thing: one dot per video coloured by platform, and d3.contourDensity
 * iso-lines over the whole cloud.
 *
 * Everything is seeded (mulberry32); nothing uses Math.random.
 */

export type PlatformKey = 'youtube' | 'tiktok' | 'netflix';

export const PLATFORMS: Record<PlatformKey, { name: string; dot: string }> = {
    youtube: { name: 'YouTube', dot: '#ff3e8e' },
    tiktok: { name: 'TikTok', dot: '#6fe09a' },
    netflix: { name: 'Netflix', dot: '#ffd23f' },
};
export const PLATFORM_KEYS: PlatformKey[] = ['youtube', 'tiktok', 'netflix'];

/** Shown wherever the platform names appear: landing, upload screen, map legend. */
export const PLATFORM_DISCLAIMER =
    'Not affiliated with, endorsed by, or sponsored by YouTube, TikTok or Netflix. ' +
    'All trademarks are the property of their respective owners.';

/** The merge endpoint writes these exact group values (main.py parsers). */
export const PLATFORM_GROUP_COLORS: Record<string, string> = {
    YouTube: PLATFORMS.youtube.dot,
    TikTok: PLATFORMS.tiktok.dot,
    Netflix: PLATFORMS.netflix.dot,
};

/** The same group values → the neutral marker drawn beside that platform's row. */
export const PLATFORM_GROUP_KEYS: Record<string, PlatformKey> = {
    YouTube: 'youtube',
    TikTok: 'tiktok',
    Netflix: 'netflix',
};

export function mulberry32(a: number): () => number {
    return function () {
        let t = (a += 0x6d2b79f5);
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

export interface CloudCluster {
    id: string;
    cx: number;
    cy: number;
    rx: number;
    ry: number;
    /** Dots to draw for this cluster (illustration density). */
    n: number;
    label?: string;
    mix: Partial<Record<PlatformKey, number>>;
    dormant?: boolean;
}

export interface CloudPoint {
    x: number;
    y: number;
    p: PlatformKey;
    c: string | null;
    bright: boolean;
}

export function buildCloud(
    clusters: CloudCluster[],
    opts: { seed?: number; fraction?: number; spread?: number; noise?: number; halo?: number; w?: number; h?: number } = {},
): CloudPoint[] {
    const { seed = 1, fraction = 1, spread = 1, noise = 0, halo = 0, w = 920, h = 650 } = opts;
    const rand = mulberry32(seed);
    const g = () => (rand() + rand() + rand() + rand() - 2) / 2;
    const pick = (mix: CloudCluster['mix']): PlatformKey => {
        const keys = Object.keys(mix) as PlatformKey[];
        let r = rand();
        let acc = 0;
        let p = keys[0];
        for (const k of keys) {
            acc += mix[k] ?? 0;
            if (r <= acc) {
                p = k;
                break;
            }
        }
        return p;
    };
    const pts: CloudPoint[] = [];
    clusters.forEach((c) => {
        const n = Math.round(c.n * fraction);
        for (let i = 0; i < n; i++) {
            pts.push({ x: c.cx + g() * c.rx * spread, y: c.cy + g() * c.ry * spread, p: pick(c.mix), c: c.id, bright: rand() < 0.42 });
        }
    });
    for (let i = 0; i < noise; i++) {
        pts.push({ x: rand() * w, y: rand() * h, p: PLATFORM_KEYS[Math.floor(rand() * 3)], c: null, bright: false });
    }
    // halo: sparse outliers drawn wide around random clusters — joins
    // neighbours into one landmass, as the engine's real cloud does.
    for (let i = 0; i < halo; i++) {
        const c = clusters[Math.floor(rand() * clusters.length)];
        pts.push({ x: c.cx + g() * c.rx * 2.9 * spread, y: c.cy + g() * c.ry * 2.9 * spread, p: pick(c.mix), c: null, bright: false });
    }
    return pts;
}

export function scaleClusters(cl: CloudCluster[], sx: number, sy: number): CloudCluster[] {
    return cl.map((c) => ({ ...c, cx: c.cx * sx, cy: c.cy * sy, rx: c.rx * sx, ry: c.ry * sy }));
}

/** One <path> per platform × state so a 1,200-dot cloud costs ~12 nodes. */
export function dotsPath(pts: CloudPoint[], r: number): string {
    let d = '';
    for (const p of pts) {
        d += `M${(p.x - r).toFixed(1)} ${p.y.toFixed(1)}a${r} ${r} 0 1 0 ${(r * 2).toFixed(1)} 0a${r} ${r} 0 1 0 ${(-r * 2).toFixed(1)} 0`;
    }
    return d;
}

export type CloudState = 'faded' | 'dim' | 'bright' | 'sel';
export const CLOUD_STATES: Record<CloudState, { r: number; o: number }> = {
    faded: { r: 1.5, o: 0.12 },
    dim: { r: 1.7, o: 0.32 },
    bright: { r: 2.1, o: 0.82 },
    sel: { r: 2.5, o: 1 },
};

export function bucketCloud(
    pts: CloudPoint[],
    opts: { selected?: string | null; faded?: string[]; scale?: number; dimOpacity?: number } = {},
): Array<{ key: string; d: string; fill: string; opacity: number }> {
    const { selected = null, faded = [], scale = 1, dimOpacity = 0.32 } = opts;
    const buckets = new Map<string, CloudPoint[]>();
    for (const pt of pts) {
        const st: CloudState = selected && pt.c === selected ? 'sel' : pt.c && faded.includes(pt.c) ? 'faded' : pt.bright ? 'bright' : 'dim';
        const k = `${pt.p}|${st}`;
        if (!buckets.has(k)) buckets.set(k, []);
        buckets.get(k)!.push(pt);
    }
    return Array.from(buckets.entries()).map(([k, list]) => {
        const [p, st] = k.split('|') as [PlatformKey, CloudState];
        const S = CLOUD_STATES[st];
        return { key: k, d: dotsPath(list, S.r * scale), fill: PLATFORMS[p].dot, opacity: st === 'dim' ? dimOpacity : S.o };
    });
}

// ─── Density contours (KDE + marching squares) ────────────────────────────
// Iso-lines of point density over the whole cloud — the engine's real
// rendering — not per-cluster outlines.

export function densityGrid(pts: CloudPoint[], w: number, h: number, cell: number, sigma: number) {
    const nx = Math.ceil(w / cell) + 1;
    const ny = Math.ceil(h / cell) + 1;
    const g = new Float32Array(nx * ny);
    const rad = Math.ceil((sigma * 3) / cell);
    const k = -1 / (2 * sigma * sigma);
    for (const p of pts) {
        const cx = p.x / cell;
        const cy = p.y / cell;
        const x0 = Math.max(0, Math.floor(cx) - rad);
        const x1 = Math.min(nx - 1, Math.floor(cx) + rad);
        const y0 = Math.max(0, Math.floor(cy) - rad);
        const y1 = Math.min(ny - 1, Math.floor(cy) + rad);
        for (let iy = y0; iy <= y1; iy++) {
            for (let ix = x0; ix <= x1; ix++) {
                const dx = (ix - cx) * cell;
                const dy = (iy - cy) * cell;
                g[iy * nx + ix] += Math.exp((dx * dx + dy * dy) * k);
            }
        }
    }
    let max = 0;
    for (let i = 0; i < g.length; i++) if (g[i] > max) max = g[i];
    return { g, nx, ny, cell, max };
}

const MS_EDGES: number[][][] = [
    [], [[3, 2]], [[2, 1]], [[3, 1]], [[0, 1]], [[3, 0], [2, 1]], [[0, 2]], [[3, 0]],
    [[3, 0]], [[0, 2]], [[3, 2], [0, 1]], [[0, 1]], [[3, 1]], [[2, 1]], [[3, 2]], [],
];

export const CONTOUR_LEVELS = [0.018, 0.04, 0.07, 0.11, 0.16, 0.23, 0.31, 0.41, 0.53, 0.67, 0.82];

export function contourPaths(field: ReturnType<typeof densityGrid>, levels: number[] = CONTOUR_LEVELS): string[] {
    const { g, nx, ny, cell, max } = field;
    return levels.map((f) => {
        const l = f * max;
        let d = '';
        const pt = (e: number, i: number, j: number, a: number, b: number, c: number, dd: number): [number, number] => {
            const x0 = i * cell;
            const y0 = j * cell;
            if (e === 0) return [x0 + (cell * (l - a)) / (b - a), y0];
            if (e === 1) return [x0 + cell, y0 + (cell * (l - b)) / (c - b)];
            if (e === 2) return [x0 + (cell * (l - dd)) / (c - dd), y0 + cell];
            return [x0, y0 + (cell * (l - a)) / (dd - a)];
        };
        for (let j = 0; j < ny - 1; j++) {
            for (let i = 0; i < nx - 1; i++) {
                const a = g[j * nx + i];
                const b = g[j * nx + i + 1];
                const c = g[(j + 1) * nx + i + 1];
                const dd = g[(j + 1) * nx + i];
                const idx = (a >= l ? 8 : 0) | (b >= l ? 4 : 0) | (c >= l ? 2 : 0) | (dd >= l ? 1 : 0);
                for (const [e1, e2] of MS_EDGES[idx]) {
                    const p1 = pt(e1, i, j, a, b, c, dd);
                    const p2 = pt(e2, i, j, a, b, c, dd);
                    d += `M${p1[0].toFixed(1)} ${p1[1].toFixed(1)}L${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
                }
            }
        }
        return d;
    });
}

/** Sample clusters for the hero illustration — invented, generic subjects. */
export const SAMPLE_CLUSTERS: CloudCluster[] = [
    { id: 'woodworking', cx: 290, cy: 300, rx: 90, ry: 70, n: 260, label: 'woodworking project builds', mix: { youtube: 0.7, tiktok: 0.3 } },
    { id: 'boardgames', cx: 380, cy: 392, rx: 70, ry: 55, n: 170, label: 'board game playthroughs', mix: { youtube: 0.45, tiktok: 0.55 } },
    { id: 'photography', cx: 470, cy: 200, rx: 85, ry: 60, n: 220, label: 'street photography tips', mix: { tiktok: 0.8, youtube: 0.2 } },
    { id: 'music', cx: 520, cy: 320, rx: 75, ry: 60, n: 190, label: 'live music sessions', mix: { tiktok: 0.65, youtube: 0.35 } },
    { id: 'film', cx: 655, cy: 348, rx: 65, ry: 55, n: 130, label: 'film review essays', mix: { youtube: 0.45, tiktok: 0.3, netflix: 0.25 } },
    { id: 'gardening', cx: 632, cy: 182, rx: 60, ry: 45, n: 100, label: 'home gardening guides', mix: { tiktok: 0.85, youtube: 0.15 } },
    { id: 'cycling', cx: 215, cy: 440, rx: 60, ry: 48, n: 95, label: 'cycling race recaps', mix: { youtube: 0.5, tiktok: 0.5 } },
    { id: 'nature', cx: 745, cy: 245, rx: 55, ry: 48, n: 70, label: 'nature documentary series', mix: { netflix: 0.88, youtube: 0.12 } },
    { id: 'baking', cx: 690, cy: 455, rx: 55, ry: 42, n: 55, label: 'baking and recipes', mix: { tiktok: 0.45, youtube: 0.35, netflix: 0.2 } },
    { id: 'travel', cx: 430, cy: 505, rx: 50, ry: 36, n: 40, label: 'travel destination guides', mix: { tiktok: 0.8, youtube: 0.2 } },
    { id: 'astronomy', cx: 800, cy: 400, rx: 40, ry: 32, n: 18, label: 'astronomy explainers', mix: { youtube: 0.85, netflix: 0.15 } },
    { id: 'archive', cx: 120, cy: 565, rx: 40, ry: 28, n: 70, label: 'classic radio archives', mix: { youtube: 0.97, netflix: 0.03 }, dormant: true },
    { id: 'languages', cx: 822, cy: 98, rx: 28, ry: 22, n: 16, label: 'language learning tips', mix: { youtube: 0.9, tiktok: 0.1 } },
];

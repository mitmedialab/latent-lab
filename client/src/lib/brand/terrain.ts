/**
 * Filescape terrain renderer (ADR-074) — a compact port of the handoff's
 * `terrain.jsx`, ported conceptually as its README asks: a density field of
 * anisotropic Gaussians, marching-squares iso-lines at levels relative to
 * the field maximum, joined into polylines and smoothed Catmull-Rom → cubic
 * Béziers. The handoff's `scatter()` (mock points) is deliberately NOT
 * ported: on the map the real projected points are the data.
 *
 * Used for decorative miniatures (the New Landscape dropwell) where there is
 * no data yet. The map itself draws its contours from real point density
 * via d3.contourDensity with the same stroke ramp — see Visualization.
 */

export interface TerrainSeed {
    x: number;
    y: number;
    /** σ along x (px). */
    sx: number;
    /** σ along y (px); defaults to sx. */
    sy?: number;
    /** Weight — in production, cluster member count. */
    w: number;
}

export const TERRAIN_LEVELS = [0.045, 0.075, 0.115, 0.165, 0.23, 0.31, 0.41, 0.53, 0.67, 0.83];

/** Stroke ramp from the handoff: opacity 0.14 + i·0.02, width 0.8 → 0.95. */
export const TERRAIN_INK = '#0F2740';
export function terrainStroke(level: number): { opacity: number; width: number } {
    return { opacity: 0.14 + level * 0.02, width: level < 3 ? 0.8 : 0.95 };
}

type Pt = [number, number];

function buildField(seeds: TerrainSeed[], W: number, H: number, step: number) {
    const cols = Math.floor(W / step) + 1;
    const rows = Math.floor(H / step) + 1;
    const f = new Float32Array(cols * rows);
    let max = 0;
    for (let j = 0; j < rows; j++) {
        for (let i = 0; i < cols; i++) {
            const x = i * step;
            const y = j * step;
            let v = 0;
            for (const s of seeds) {
                const dx = (x - s.x) / s.sx;
                const dy = (y - s.y) / (s.sy ?? s.sx);
                v += s.w * Math.exp(-(dx * dx + dy * dy) / 2);
            }
            f[j * cols + i] = v;
            if (v > max) max = v;
        }
    }
    return { f, cols, rows, step, max };
}

function isoLines(
    field: { f: Float32Array; cols: number; rows: number; step: number },
    level: number,
): Pt[][] {
    const { f, cols, rows, step } = field;
    const at = (i: number, j: number) => f[j * cols + i];
    const segs: [Pt, Pt][] = [];
    const ip = (x1: number, y1: number, v1: number, x2: number, y2: number, v2: number): Pt => {
        const t = (level - v1) / (v2 - v1 || 1e-6);
        return [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t];
    };
    for (let j = 0; j < rows - 1; j++) {
        for (let i = 0; i < cols - 1; i++) {
            const x = i * step;
            const y = j * step;
            const x2 = x + step;
            const y2 = y + step;
            const tl = at(i, j);
            const tr = at(i + 1, j);
            const br = at(i + 1, j + 1);
            const bl = at(i, j + 1);
            const idx =
                (tl >= level ? 8 : 0) | (tr >= level ? 4 : 0) | (br >= level ? 2 : 0) | (bl >= level ? 1 : 0);
            if (idx === 0 || idx === 15) continue;
            const T = () => ip(x, y, tl, x2, y, tr);
            const R = () => ip(x2, y, tr, x2, y2, br);
            const B = () => ip(x, y2, bl, x2, y2, br);
            const L = () => ip(x, y, tl, x, y2, bl);
            switch (idx) {
                case 1: case 14: segs.push([L(), B()]); break;
                case 2: case 13: segs.push([B(), R()]); break;
                case 3: case 12: segs.push([L(), R()]); break;
                case 4: case 11: segs.push([T(), R()]); break;
                case 6: case 9: segs.push([T(), B()]); break;
                case 7: case 8: segs.push([L(), T()]); break;
                case 5: segs.push([L(), T()], [B(), R()]); break;
                case 10: segs.push([T(), R()], [L(), B()]); break;
            }
        }
    }
    // Join segments end-to-end into polylines.
    const key = (p: Pt) => `${Math.round(p[0] * 50)},${Math.round(p[1] * 50)}`;
    const map = new Map<string, number[]>();
    segs.forEach((s, n) => {
        for (const p of s) {
            const k = key(p);
            if (!map.has(k)) map.set(k, []);
            map.get(k)!.push(n);
        }
    });
    const used = new Set<number>();
    const lines: Pt[][] = [];
    for (let n = 0; n < segs.length; n++) {
        if (used.has(n)) continue;
        used.add(n);
        const line: Pt[] = [segs[n][0], segs[n][1]];
        for (let dir = 0; dir < 2; dir++) {
            let end = dir === 0 ? line[line.length - 1] : line[0];
            for (let guard = 0; guard < 4000; guard++) {
                const cands = map.get(key(end)) || [];
                const nxt = cands.find((c) => !used.has(c));
                if (nxt === undefined) break;
                used.add(nxt);
                const [a, b] = segs[nxt];
                const other = key(a) === key(end) ? b : a;
                if (dir === 0) line.push(other);
                else line.unshift(other);
                end = other;
            }
        }
        if (line.length > 3) lines.push(line);
    }
    return lines;
}

/** Catmull-Rom → cubic Bézier, so contours read as organic, not faceted. */
function smoothPath(pts: Pt[]): string {
    if (pts.length < 3) return '';
    const closed = Math.hypot(pts[0][0] - pts[pts.length - 1][0], pts[0][1] - pts[pts.length - 1][1]) < 1.2;
    const p = closed ? pts.slice(0, -1) : pts;
    const n = p.length;
    let d = `M${p[0][0].toFixed(1)},${p[0][1].toFixed(1)}`;
    const lim = closed ? n : n - 1;
    for (let i = 0; i < lim; i++) {
        const p0 = p[(i - 1 + n) % n];
        const p1 = p[i];
        const p2 = p[(i + 1) % n];
        const p3 = p[(i + 2) % n];
        const c1x = p1[0] + (p2[0] - p0[0]) / 6;
        const c1y = p1[1] + (p2[1] - p0[1]) / 6;
        const c2x = p2[0] - (p3[0] - p1[0]) / 6;
        const c2y = p2[1] - (p3[1] - p1[1]) / 6;
        d += `C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
    }
    return d + (closed ? 'Z' : '');
}

export interface TerrainContour {
    d: string;
    /** Iso level index, 0 = outermost. */
    level: number;
}

/** Iso-contour SVG paths for a set of seeds over a W×H field. */
export function buildTerrainPaths(
    seeds: TerrainSeed[],
    W: number,
    H: number,
    opts: { step?: number; levels?: number[] } = {},
): TerrainContour[] {
    const step = opts.step ?? 9;
    const field = buildField(seeds, W, H, step);
    if (field.max <= 0) return [];
    const levels = opts.levels ?? TERRAIN_LEVELS;
    const out: TerrainContour[] = [];
    levels.forEach((lv, li) => {
        isoLines(field, lv * field.max).forEach((line) => {
            const d = smoothPath(line);
            if (d) out.push({ d, level: li });
        });
    });
    return out;
}

export interface TerrainPoint {
    x: number;
    y: number;
    r: number;
    tone: string;
    core: boolean;
}

/**
 * Seeded Gaussian scatter around each seed — for ILLUSTRATIONS only (the
 * marketing hero window), never for the map, where the real projected
 * points are the data. Deterministic (seeded LCG), so the artwork is
 * stable across renders. Mirrors the handoff's `scatter()`.
 */
export function scatterPoints(
    seeds: Array<TerrainSeed & { n?: number; tone?: string }>,
    mult = 1,
): TerrainPoint[] {
    const pts: TerrainPoint[] = [];
    seeds.forEach((s, si) => {
        let st = si * 137 + 11;
        const r = () => {
            st = (st * 9301 + 49297) % 233280;
            return st / 233280;
        };
        const gauss = () => Math.sqrt(-2 * Math.log(r() || 1e-9)) * Math.cos(2 * Math.PI * r());
        const n = Math.round((s.n ?? 90) * mult);
        for (let i = 0; i < n; i++) {
            const gx = gauss();
            const gy = gauss();
            if (Math.abs(gx) > 2.3 || Math.abs(gy) > 2.3) {
                i--;
                continue;
            }
            pts.push({
                x: s.x + gx * s.sx * 0.78,
                y: s.y + gy * (s.sy ?? s.sx) * 0.78,
                r: 1.6 + r() * 1.5,
                tone: s.tone ?? TERRAIN_INK,
                core: Math.hypot(gx, gy) < 0.7,
            });
        }
    });
    return pts;
}

/** The handoff's dropwell miniature seeds (230×110 field). Decorative. */
export const DROPWELL_SEEDS: TerrainSeed[] = [
    { x: 92, y: 58, sx: 26, sy: 20, w: 1 },
    { x: 150, y: 46, sx: 22, sy: 17, w: 0.8 },
    { x: 178, y: 78, sx: 16, sy: 12, w: 0.45 },
];

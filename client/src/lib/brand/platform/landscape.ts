/**
 * Latent-landscape drawing helpers shared by the platform landing's canvases
 * (`ScrollField` in the hero and Join sections, the three engine-view demos).
 * Ported from the design handoff's `hero-field.jsx`: seeded RNG, two-octave
 * value noise, marching-squares iso-lines over a field of anisotropic
 * gaussians, and canvas fitting that follows ancestor transforms.
 */

export type LLTheme = 'dark' | 'light';

/** Cluster palette — the brand's neon signature (dark) and its light-mode inks. */
export const LL_DARK = ['#a06bff', '#ff5fa8', '#ff7a5c', '#ffc758', '#5dd58f', '#3fd6c8', '#5aa6ff', '#c25fff'];
export const LL_LIGHT = ['#6b3fcc', '#cc3f7a', '#cc5532', '#b88227', '#2e8a55', '#2299a0', '#3568bb', '#9536bb'];
export const llPalette = (theme: LLTheme) => (theme === 'light' ? LL_LIGHT : LL_DARK);

export function llRng(seed: number): () => number {
    let s = (seed * 9301 + 49297) % 233280;
    return () => {
        s = (s * 9301 + 49297) % 233280;
        return s / 233280;
    };
}

/** Seeded two-octave value noise in roughly [-1, 1]. */
export function llNoise2D(seed: number): (x: number, y: number) => number {
    const rnd = llRng(seed);
    const N = 64;
    const g = new Float32Array(N * N);
    for (let i = 0; i < g.length; i++) g[i] = rnd() * 2 - 1;
    const at = (x: number, y: number) => g[(((y % N) + N) % N) * N + (((x % N) + N) % N)];
    const sm = (t: number) => t * t * (3 - 2 * t);
    const one = (x: number, y: number) => {
        const x0 = Math.floor(x);
        const y0 = Math.floor(y);
        const fx = sm(x - x0);
        const fy = sm(y - y0);
        const a = at(x0, y0);
        const b = at(x0 + 1, y0);
        const c = at(x0, y0 + 1);
        const d = at(x0 + 1, y0 + 1);
        const top = a + (b - a) * fx;
        const bot = c + (d - c) * fx;
        return top + (bot - top) * fy;
    };
    return (x, y) => one(x, y) * 0.65 + one(x * 2.1 + 7.3, y * 2.1 + 3.1) * 0.35;
}

export interface Cluster {
    x: number;
    y: number;
    color: string;
    /** radius as a fraction of canvas height */
    r: number;
    sx: number;
    sy: number;
    cos: number;
    sin: number;
    era: number;
    par: number;
    vx: number;
    vy: number;
    shift: number;
}

export function llClusters(
    rnd: () => number,
    n: number,
    colors: string[],
    { x0 = 0.1, x1 = 0.9 }: { x0?: number; x1?: number } = {},
): Cluster[] {
    return Array.from({ length: n }, (_, i) => {
        const ang = rnd() * Math.PI;
        return {
            x: x0 + rnd() * (x1 - x0),
            y: 0.16 + rnd() * 0.68,
            color: colors[i % colors.length],
            r: 0.07 + rnd() * 0.08,
            sx: 0.85 + rnd() * 0.6,
            sy: 0.5 + rnd() * 0.4,
            cos: Math.cos(ang),
            sin: Math.sin(ang),
            era: 0.1 + rnd() * 0.8,
            par: 0.1 + rnd() * 0.25,
            vx: (rnd() - 0.5) * 0.00012,
            vy: (rnd() - 0.5) * 0.00012,
            shift: 0,
        };
    });
}

export interface FieldPoint {
    ci: number;
    ox: number;
    oy: number;
    size: number;
    born: number;
    depth: number;
    lat: number;
    phase: number;
    px: number;
    py: number;
    vx: number;
    vy: number;
    a: number;
    g: number;
}

export function llPoints(rnd: () => number, clusters: Cluster[], n: number): FieldPoint[] {
    return Array.from({ length: n }, () => {
        const ci = Math.floor(rnd() * clusters.length);
        const c = clusters[ci];
        const a = rnd() * 6.283;
        const rr = Math.pow(rnd(), 1.5) * c.r;
        const u = Math.cos(a) * rr * c.sx;
        const v = Math.sin(a) * rr * c.sy;
        return {
            ci,
            ox: u * c.cos - v * c.sin,
            oy: u * c.sin + v * c.cos,
            size: 1.2 + rnd() * 2,
            born: Math.min(1, Math.max(0, c.era + (rnd() - 0.5) * 0.9)),
            depth: 0.5 + rnd() * 0.9,
            lat: (rnd() - 0.5) * 2,
            phase: rnd() * 6.283,
            px: 0,
            py: 0,
            vx: 0,
            vy: 0,
            a: 1,
            g: 0,
        };
    });
}

/**
 * Backing store matches on-screen pixels (including ancestor transforms —
 * the demo frame's scale); drawing space stays in the canvas's own CSS pixels.
 */
export function llFitCanvas(cvs: HTMLCanvasElement, ctx: CanvasRenderingContext2D): DOMRect {
    const r = cvs.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const bw = Math.max(1, Math.round(r.width * dpr));
    const bh = Math.max(1, Math.round(r.height * dpr));
    if (cvs.width !== bw || cvs.height !== bh) {
        cvs.width = bw;
        cvs.height = bh;
    }
    ctx.setTransform(bw / Math.max(1, cvs.clientWidth), 0, 0, bh / Math.max(1, cvs.clientHeight), 0, 0);
    return r;
}

/** Calls `onChange` as the element enters and leaves the viewport. */
export function llWatchVisible(el: Element, onChange: (visible: boolean) => void): () => void {
    if (typeof IntersectionObserver === 'undefined') {
        onChange(true);
        return () => {};
    }
    const io = new IntersectionObserver(([e]) => onChange(e.isIntersecting));
    io.observe(el);
    return () => io.disconnect();
}

/** Marching-squares edge pairs, indexed by corner mask (TL=8, TR=4, BR=2, BL=1). Edges: 0 top · 1 right · 2 bottom · 3 left. */
const LL_MS: number[][][] = [
    [], [[3, 2]], [[2, 1]], [[3, 1]], [[0, 1]], [[0, 1], [3, 2]], [[0, 2]], [[0, 3]],
    [[0, 3]], [[0, 2]], [[0, 3], [2, 1]], [[0, 1]], [[3, 1]], [[2, 1]], [[3, 2]], [],
];
export const LL_LEVELS = [0.09, 0.14, 0.21, 0.3, 0.42, 0.56, 0.72];

export interface FieldGaussian {
    cx: number;
    cy: number;
    sx: number;
    sy: number;
    cos: number;
    sin: number;
    /** weight — the fraction of the cluster's points currently active */
    wk: number;
}

export function llDrawContours(
    ctx: CanvasRenderingContext2D,
    {
        w, h, field, noise, t = 0, color, cell = 11, warp = 0.16, levels = LL_LEVELS, lineWidth = 1,
    }: {
        w: number;
        h: number;
        field: FieldGaussian[];
        noise: (x: number, y: number) => number;
        t?: number;
        color: string;
        cell?: number;
        warp?: number;
        levels?: number[];
        lineWidth?: number;
    },
): void {
    const cols = Math.floor(w / cell) + 2;
    const rows = Math.floor(h / cell) + 2;
    const f = new Float32Array(cols * rows);
    const nsc = 1 / 240;
    for (let j = 0; j < rows; j++) {
        const y = j * cell;
        for (let i = 0; i < cols; i++) {
            const x = i * cell;
            let v = 0;
            for (let k = 0; k < field.length; k++) {
                const c = field[k];
                if (c.wk <= 0) continue;
                const dx = x - c.cx;
                const dy = y - c.cy;
                const u = dx * c.cos + dy * c.sin;
                const vv = -dx * c.sin + dy * c.cos;
                const e = (u * u) / (2 * c.sx * c.sx) + (vv * vv) / (2 * c.sy * c.sy);
                if (e < 9) v += c.wk * Math.exp(-e);
            }
            f[j * cols + i] = v + warp * noise(x * nsc + t, y * nsc - t * 0.6);
        }
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.lineJoin = 'round';
    const lerp = (L: number, p: number, q: number) => {
        const dd = q - p;
        return dd === 0 ? 0.5 : Math.min(1, Math.max(0, (L - p) / dd));
    };
    for (const L of levels) {
        ctx.beginPath();
        for (let j = 0; j < rows - 1; j++) {
            for (let i = 0; i < cols - 1; i++) {
                const a = f[j * cols + i];
                const b = f[j * cols + i + 1];
                const c = f[(j + 1) * cols + i + 1];
                const d = f[(j + 1) * cols + i];
                const idx = (a > L ? 8 : 0) | (b > L ? 4 : 0) | (c > L ? 2 : 0) | (d > L ? 1 : 0);
                if (idx === 0 || idx === 15) continue;
                const x0 = i * cell;
                const y0 = j * cell;
                const ex = [x0 + cell * lerp(L, a, b), x0 + cell, x0 + cell * lerp(L, d, c), x0];
                const ey = [y0, y0 + cell * lerp(L, b, c), y0 + cell, y0 + cell * lerp(L, a, d)];
                for (const [e0, e1] of LL_MS[idx]) {
                    ctx.moveTo(ex[e0], ey[e0]);
                    ctx.lineTo(ex[e1], ey[e1]);
                }
            }
        }
        ctx.stroke();
    }
}

export const llSstep = (a: number, b: number, x: number) => {
    const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
    return t * t * (3 - 2 * t);
};
export const llLerp = (a: number, b: number, t: number) => a + (b - a) * t;
/** Ease-in-out over [a, b] of the loop phase. */
export const llSeg = (ph: number, a: number, b: number) => {
    const t = Math.min(1, Math.max(0, (ph - a) / (b - a)));
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
};

export function llRoundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
}

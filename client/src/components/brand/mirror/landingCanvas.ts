/**
 * The two canvases of the Mirror landing, ported from mirror-design/
 * mirror-landing.html (no external hosts, no Math.random: everything is
 * seeded). Each starter draws into the canvas it is given and returns a
 * cleanup that stops its loop and observers.
 *
 *   startHeroMirror     the hero background: a sample mirror growing in watch
 *                       order, dotted density contours over it, then breathing.
 *   startResearchStage  the pinned Research map: 12 scenes (grow, zoom to a
 *                       theme and a video, 27 participant marks, the paper).
 */
import { CLUSTERS, MONTHS } from '@/lib/brand/mirror/landingData';

const PC = ['#FF3E8E', '#6FE09A', '#FFD23F'];
const INK = '#F2F2F2';
const SOFT = '#BDBDBD';
const MUTE = '#8A8A8A';

const prefersReducedMotion = () =>
    typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const dpr = () => Math.min(2, window.devicePixelRatio || 1);

function lcg(seed: number) {
    let s = seed;
    return () => (s = (s * 16807) % 2147483647) / 2147483647;
}

type Seg = (p: number[], q: number[]) => void;
/** One marching-squares cell; draws the iso-line segments for level L. */
function cell(a: number, b: number, c: number, e: number, L: number, x: number, y: number, step: number, s: Seg) {
    const k = (a > L ? 1 : 0) | ((b > L ? 1 : 0) << 1) | ((c > L ? 1 : 0) << 2) | ((e > L ? 1 : 0) << 3);
    if (k === 0 || k === 15) return;
    const lp = (p: number, q: number) => (L - p) / (q - p);
    const T = [x + lp(a, b) * step, y];
    const R = [x + step, y + lp(b, c) * step];
    const B = [x + lp(e, c) * step, y + step];
    const Lf = [x, y + lp(a, e) * step];
    switch (k) {
        case 1:
        case 14:
            s(Lf, T);
            break;
        case 2:
        case 13:
            s(T, R);
            break;
        case 3:
        case 12:
            s(Lf, R);
            break;
        case 4:
        case 11:
            s(R, B);
            break;
        case 5:
            s(Lf, T);
            s(R, B);
            break;
        case 6:
        case 9:
            s(T, B);
            break;
        case 7:
        case 8:
            s(Lf, B);
            break;
        case 10:
            s(T, R);
            s(Lf, B);
            break;
    }
}

/* ------------------------------------------------------------------ */
/* Hero: the mirror itself, growing in watch order, then breathing.    */
/* ------------------------------------------------------------------ */

export function startHeroMirror(cv: HTMLCanvasElement, opts: { fullBleed?: boolean } = {}): () => void {
    const reduce = prefersReducedMotion();
    const rnd = lcg(161);
    const gauss = () => {
        let u = 0,
            v = 0;
        while (!u) u = rnd();
        while (!v) v = rnd();
        return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
    };
    const cdf = [0, 1, 2].map((p) => {
        let s = 0;
        const a = MONTHS.map((m) => (s += m[p + 1] as number));
        return a.map((v) => v / s);
    });
    const pickMonth = (p: number) => {
        const r = rnd(),
            a = cdf[p];
        let lo = 0,
            hi = a.length - 1;
        while (lo < hi) {
            const mid = (lo + hi) >> 1;
            if (a[mid] < r) lo = mid + 1;
            else hi = mid;
        }
        return lo;
    };
    const mixFor = (l: string) =>
        /netflix|film|drama|series|movie|anime|season|coming of/i.test(l)
            ? [0.15, 0.1, 0.75]
            : /oxford|internet|ai|lecture|study|studies|ethic|research|sandra|privacy|algorithm|tech|platfo|alumni/i.test(l)
              ? [0.82, 0.15, 0.03]
              : [0.3, 0.66, 0.04];

    type P = { x: number; y: number; cx: number; cy: number; p: number; m: number; k: number; t: number };
    const pts: P[] = [];
    CLUSTERS.forEach(([label, n, x, y]) => {
        const mix = mixFor(label),
            sd = 0.18 + Math.sqrt(n) / 60;
        for (let k = 0; k < n; k++) {
            const r = rnd(),
                p = r < mix[0] ? 0 : r < mix[0] + mix[1] ? 1 : 2;
            pts.push({ x: x + gauss() * sd, y: y + gauss() * sd, cx: x, cy: y, p, m: pickMonth(p), k: 0, t: 0 });
            rnd();
        }
    });
    const q = (a: number[], f: number) => a[Math.floor(f * (a.length - 1))];
    const xs = pts.map((p) => p.x).sort((a, b) => a - b),
        ys = pts.map((p) => p.y).sort((a, b) => a - b);
    const B = { x0: q(xs, 0.01), x1: q(xs, 0.99), y0: q(ys, 0.01), y1: q(ys, 0.99) };
    pts.forEach((o) => {
        o.k = o.m + rnd();
    });
    [...pts]
        .sort((a, b) => a.k - b.k)
        .forEach((o, i, arr) => {
            o.t = i / arr.length;
        });

    const GROW = 11000,
        POP = 1100,
        FULL = GROW + POP,
        MIN = FULL * 0.3,
        PERIOD = 18000;
    const effAt = (ms: number) =>
        ms < FULL ? ms : MIN + (FULL - MIN) * (0.5 + 0.5 * Math.cos((2 * Math.PI * (ms - FULL)) / PERIOD));
    const ease = (t: number) => 1 - Math.pow(1 - t, 3);
    const prog = (o: P, eff: number) => {
        const a = (eff - o.t * GROW) / POP;
        return a <= 0 ? 0 : a >= 1 ? 1 : ease(a);
    };

    let W = 0,
        H = 0,
        d = 1,
        R = 1.6,
        BW = 1;
    let A = { x0: 0, x1: 1, y0: 0, y1: 1 };
    const STEP = 9,
        LEVELS = [0.03, 0.08, 0.16, 0.3, 0.5, 0.75];
    let nx = 0,
        ny = 0,
        KR = 0,
        fullMax = 1;
    let F = new Float32Array(1);
    let terr: HTMLCanvasElement | null = null,
        tg: CanvasRenderingContext2D | null = null;
    const sx = (x: number) => A.x0 + ((x - B.x0) / (B.x1 - B.x0)) * (A.x1 - A.x0);
    const sy = (y: number) => A.y0 + ((B.y1 - y) / (B.y1 - B.y0)) * (A.y1 - A.y0);

    function field(eff: number) {
        F.fill(0);
        let mx = 0;
        const S = 2 * KR + 1,
            gx = new Float32Array(S),
            gy = new Float32Array(S),
            inv = 1 / (2 * BW * BW);
        for (let k = 0; k < pts.length; k += 3) {
            const o = pts[k],
                e = prog(o, eff);
            if (!e) continue;
            const X = sx(o.cx + (o.x - o.cx) * e) / STEP,
                Y = sy(o.cy + (o.y - o.cy) * e) / STEP,
                ci = Math.round(X),
                cj = Math.round(Y);
            for (let a = 0; a < S; a++) {
                const di = (ci - KR + a - X) * STEP,
                    dj = (cj - KR + a - Y) * STEP;
                gx[a] = Math.exp(-di * di * inv);
                gy[a] = Math.exp(-dj * dj * inv) * e;
            }
            const j0 = Math.max(0, cj - KR),
                j1 = Math.min(ny - 1, cj + KR),
                i0 = Math.max(0, ci - KR),
                i1 = Math.min(nx - 1, ci + KR);
            for (let j = j0; j <= j1; j++) {
                const row = j * nx,
                    wy = gy[j - cj + KR],
                    o2 = KR - ci;
                for (let i = i0; i <= i1; i++) F[row + i] += gx[i + o2] * wy;
            }
        }
        for (let i = 0; i < F.length; i++) if (F[i] > mx) mx = F[i];
        return mx;
    }
    function size() {
        const bx = cv.getBoundingClientRect();
        W = Math.max(1, bx.width);
        H = Math.max(1, bx.height);
        d = dpr();
        cv.width = Math.round(W * d);
        cv.height = Math.round(H * d);
        A = opts.fullBleed
            ? { x0: W * 0.02, x1: W * 0.98, y0: H * 0.06, y1: H * 0.98 }
            : W > 900
              ? { x0: W * 0.36, x1: W * 0.98, y0: H * 0.1, y1: H * 0.94 }
              : { x0: W * 0.03, x1: W * 0.97, y0: H * 0.18, y1: H * 0.97 };
        R = W < 500 ? 1.2 : 1.6;
        nx = Math.ceil(W / STEP) + 1;
        ny = Math.ceil(H / STEP) + 1;
        F = new Float32Array(nx * ny);
        BW = Math.min(A.x1 - A.x0, A.y1 - A.y0) * 0.05;
        KR = Math.ceil((BW * 2.5) / STEP);
        terr = document.createElement('canvas');
        terr.width = cv.width;
        terr.height = cv.height;
        tg = terr.getContext('2d');
        fullMax = field(FULL) || 1;
    }
    function contours() {
        if (!tg) return;
        const g = tg;
        g.setTransform(d, 0, 0, d, 0, 0);
        g.clearRect(0, 0, W, H);
        g.strokeStyle = 'rgba(255,255,255,.62)';
        g.lineWidth = 1.3;
        g.setLineDash([1.2, 4.2]);
        g.lineCap = 'round';
        const s: Seg = (p, q2) => {
            g.moveTo(p[0], p[1]);
            g.lineTo(q2[0], q2[1]);
        };
        for (const lv of LEVELS) {
            const L = lv * fullMax;
            g.beginPath();
            for (let j = 0; j < ny - 1; j++)
                for (let i = 0; i < nx - 1; i++)
                    cell(F[j * nx + i], F[j * nx + i + 1], F[(j + 1) * nx + i + 1], F[(j + 1) * nx + i], L, i * STEP, j * STEP, STEP, s);
            g.stroke();
        }
    }
    function draw(eff: number, now: number) {
        const g = cv.getContext('2d');
        if (!g) return;
        field(eff);
        contours();
        g.setTransform(1, 0, 0, 1, 0, 0);
        g.clearRect(0, 0, cv.width, cv.height);
        g.setTransform(d, 0, 0, d, 0, 0);
        for (let p = 0; p < 3; p++) {
            g.fillStyle = PC[p];
            for (const o of pts) {
                if (o.p !== p) continue;
                const e = prog(o, eff);
                if (!e) continue;
                g.globalAlpha = 0.7 * Math.min(1, e * 1.6);
                const r = R * (1 + 0.8 * (1 - e)),
                    ph = o.k * 7.3,
                    dx = Math.sin(now / 1900 + ph) * 0.9,
                    dy = Math.cos(now / 2300 + ph) * 0.9;
                g.fillRect(sx(o.cx + (o.x - o.cx) * e) - r + dx, sy(o.cy + (o.y - o.cy) * e) - r + dy, r * 2, r * 2);
            }
        }
        g.globalAlpha = 1;
        g.setTransform(1, 0, 0, 1, 0, 0);
        if (terr) g.drawImage(terr, 0, 0);
    }

    let raf = 0,
        el = 0,
        last = 0,
        onScreen = true,
        stopped = false;
    function loop(now: number) {
        if (stopped) return;
        if (!onScreen || document.hidden) {
            last = 0;
            raf = requestAnimationFrame(loop);
            return;
        }
        if (last) el += Math.min(50, now - last);
        last = now;
        draw(effAt(el), el);
        raf = requestAnimationFrame(loop);
    }
    const io = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver((es) => (onScreen = es[0].isIntersecting)) : null;
    io?.observe(cv);
    let rt: ReturnType<typeof setTimeout> | undefined,
        lw = 0,
        lh = 0;
    const ro =
        typeof ResizeObserver !== 'undefined'
            ? new ResizeObserver(() => {
                  const b = cv.getBoundingClientRect();
                  if (Math.round(b.width) === lw && Math.round(b.height) === lh) return;
                  lw = Math.round(b.width);
                  lh = Math.round(b.height);
                  clearTimeout(rt);
                  rt = setTimeout(() => {
                      size();
                      if (reduce) draw(FULL, 0);
                  }, 120);
              })
            : null;
    ro?.observe(cv);
    size();
    if (reduce) draw(FULL, 0);
    else raf = requestAnimationFrame(loop);
    return () => {
        stopped = true;
        cancelAnimationFrame(raf);
        clearTimeout(rt);
        io?.disconnect();
        ro?.disconnect();
    };
}

/* ------------------------------------------------------------------ */
/* Research: the pinned map, one scene per scroll step.                */
/* ------------------------------------------------------------------ */

export interface Scene {
    cam: { x: number; y: number; z: number } | null;
    grow: number;
    when: string;
    note: string;
    years?: boolean;
    hl?: boolean;
    video?: boolean;
    marks?: number;
    paper?: boolean;
}

type MP = { x: number; y: number; p: number; t: number; ci: number };
type MC = { label: string; n: number; n0: number; x: number; y: number; i: number; dom: number };

function makeMap(seed: number, frac: number) {
    const r = lcg(seed);
    const g = () => {
        let u = 0,
            v = 0;
        while (!u) u = r();
        while (!v) v = r();
        return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
    };
    const pts: MP[] = [],
        cl: MC[] = [];
    for (const [label, n, x, y] of CLUSTERS) {
        if (r() > frac + 0.25) continue;
        const q0 = r(),
            mix = q0 < 0.05 ? [0.15, 0.1, 0.75] : q0 < 0.4 ? [0.75, 0.22, 0.03] : [0.2, 0.78, 0.02];
        const k = Math.max(3, Math.round(n * frac * (0.4 + r())));
        const sd = 0.2 + Math.sqrt(k) / 50;
        cl.push({ label, n: k, n0: n, x, y, i: cl.length, dom: 0 });
        for (let i = 0; i < k; i++) {
            const q = r(),
                p = q < mix[0] ? 0 : q < mix[0] + mix[1] ? 1 : 2;
            pts.push({ x: x + g() * sd, y: y + g() * sd, p, t: r(), ci: cl.length - 1 });
            r();
        }
    }
    const xs = pts.map((p) => p.x).sort((a, b) => a - b),
        ys = pts.map((p) => p.y).sort((a, b) => a - b),
        Q = (a: number[], f: number) => a[Math.floor(f * (a.length - 1))];
    return { pts, cl, B: { x0: Q(xs, 0.01), x1: Q(xs, 0.99), y0: Q(ys, 0.01), y1: Q(ys, 0.99) } };
}

const SM = makeMap(161, 1);
const BIG = [...SM.cl].sort((a, b) => b.n - a.n);
const FOCUS = BIG[0];
{
    const cnt = SM.cl.map(() => [0, 0, 0]);
    for (const p of SM.pts) cnt[p.ci][p.p]++;
    SM.cl.forEach((c, i) => (c.dom = cnt[i].indexOf(Math.max(...cnt[i]))));
}
const VID = SM.pts.find((p) => Math.hypot(p.x - FOCUS.x, p.y - FOCUS.y) < 0.25) || SM.pts[0];

export const SCENES: Scene[] = [
    { cam: null, grow: 0.07, when: '2017', note: '27 participants · their own exports' },
    { cam: null, grow: 0.42, when: '2022', note: 'Years of history most did not expect' },
    { cam: null, grow: 0.85, when: 'Apr 2025', note: 'Each dot is one video' },
    { cam: null, grow: 1, when: 'Jul 2025', years: true, note: 'Eight years · one picture' },
    { cam: null, grow: 1, when: '', note: 'The whole feed' },
    { cam: { x: FOCUS.x, y: FOCUS.y, z: 3.2 }, grow: 1, hl: true, when: '', note: 'A theme up close' },
    { cam: { x: VID.x, y: VID.y, z: 9 }, grow: 1, hl: true, video: true, when: '', note: 'One video' },
    { cam: null, grow: 1, marks: 22, when: '', note: 'Each mark is one of the 27 who took part' },
    { cam: null, grow: 1, marks: 19, when: '', note: 'Each mark is one of the 27 who took part' },
    { cam: null, grow: 1, marks: 15, when: '', note: 'Each mark is one of the 27 who took part' },
    { cam: null, grow: 1, marks: 11, when: '', note: 'Each mark is one of the 27 who took part' },
    { cam: null, grow: 1, paper: true, when: '', note: 'arXiv · 2504.16615' },
];
const YEARS = [2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025];
const FIGURE = ['.XXX.', '.XXX.', '.....', 'XXXXX', 'XXXXX', 'XXXXX', '.X.X.', '.X.X.'];

export function startResearchStage(st: HTMLCanvasElement, getStep: () => number): () => void {
    const reduce = prefersReducedMotion();
    const sprites = PC.map((col) => {
        const s = document.createElement('canvas');
        s.width = s.height = 64;
        const c = s.getContext('2d');
        if (c) {
            const gr = c.createRadialGradient(32, 32, 0, 32, 32, 32);
            gr.addColorStop(0, col);
            gr.addColorStop(1, 'rgba(0,0,0,0)');
            c.fillStyle = gr;
            c.fillRect(0, 0, 64, 64);
        }
        return s;
    });
    let terrain: HTMLCanvasElement | null = null,
        geom = '';
    function terrainFor(W: number, H: number, sx: (x: number) => number, sy: (y: number) => number) {
        if (terrain && geom === W + 'x' + H) return terrain;
        const step = 8,
            nx = Math.ceil(W / step) + 1,
            ny = Math.ceil(H / step) + 1,
            f = new Float32Array(nx * ny),
            bw = Math.min(W, H) * 0.045,
            rr = Math.ceil((bw * 2.5) / step);
        for (let k = 0; k < SM.pts.length; k += 2) {
            const p = SM.pts[k],
                px = sx(p.x),
                py = sy(p.y),
                cx = Math.round(px / step),
                cy = Math.round(py / step);
            for (let j = Math.max(0, cy - rr); j <= Math.min(ny - 1, cy + rr); j++)
                for (let i = Math.max(0, cx - rr); i <= Math.min(nx - 1, cx + rr); i++) {
                    const dx = i * step - px,
                        dy = j * step - py;
                    f[j * nx + i] += Math.exp(-(dx * dx + dy * dy) / (2 * bw * bw));
                }
        }
        let mx = 0;
        for (let i = 0; i < f.length; i++) mx = Math.max(mx, f[i]);
        const off = document.createElement('canvas'),
            d = dpr();
        off.width = W * d;
        off.height = H * d;
        const c = off.getContext('2d');
        if (c) {
            c.setTransform(d, 0, 0, d, 0, 0);
            c.strokeStyle = 'rgba(255,255,255,.3)';
            c.lineWidth = 1.2;
            c.setLineDash([1.2, 4.4]);
            c.lineCap = 'round';
            const s: Seg = (p, q) => {
                c.moveTo(p[0], p[1]);
                c.lineTo(q[0], q[1]);
            };
            for (const t of [0.03, 0.08, 0.16, 0.3, 0.5, 0.75]) {
                const L = t * mx;
                c.beginPath();
                for (let j = 0; j < ny - 1; j++)
                    for (let i = 0; i < nx - 1; i++)
                        cell(f[j * nx + i], f[j * nx + i + 1], f[(j + 1) * nx + i + 1], f[(j + 1) * nx + i], L, i * step, j * step, step, s);
                c.stroke();
            }
        }
        terrain = off;
        geom = W + 'x' + H;
        return off;
    }

    const nxf = (x: number) => (x - SM.B.x0) / (SM.B.x1 - SM.B.x0),
        nyf = (y: number) => (SM.B.y1 - y) / (SM.B.y1 - SM.B.y0);
    let cam = { x: 0.5, y: 0.5, z: 1, init: '' },
        growNow = 0.07,
        marksNow: number | null = null,
        raf = 0,
        stopped = false;
    const capLetter = (s: string) => s.replace(/^./, (m) => m.toUpperCase());
    const spacing = (c: CanvasRenderingContext2D, v: string) => {
        if ('letterSpacing' in c) (c as CanvasRenderingContext2D & { letterSpacing: string }).letterSpacing = v;
    };

    function frame() {
        if (stopped) return;
        const r = st.getBoundingClientRect(),
            d = dpr();
        if (!r.width || !r.height || document.hidden) {
            raf = requestAnimationFrame(frame);
            return;
        }
        const W = r.width,
            H = r.height;
        if (st.width !== Math.round(W * d) || st.height !== Math.round(H * d)) {
            st.width = Math.round(W * d);
            st.height = Math.round(H * d);
            terrain = null;
        }
        const c = st.getContext('2d');
        if (!c) return;
        c.setTransform(d, 0, 0, d, 0, 0);
        c.clearRect(0, 0, W, H);
        const S = SCENES[getStep()] || SCENES[0];
        const phone = W < 860,
            NAV = 68;
        const pad = phone
            ? { l: 16, r: 16, t: NAV + 70, b: Math.round(H * 0.46) }
            : { l: Math.max(Math.round(W * 0.36), 470), r: 48, t: NAV + 100, b: S.years ? 120 : 70 };
        const sx = (x: number) => pad.l + nxf(x) * (W - pad.l - pad.r),
            sy = (y: number) => pad.t + nyf(y) * (H - pad.t - pad.b);
        const MX = (pad.l + W - pad.r) / 2,
            MY = (pad.t + H - pad.b) / 2;
        const target = S.cam ? { x: sx(S.cam.x) / W, y: sy(S.cam.y) / H, z: S.cam.z } : { x: MX / W, y: MY / H, z: 1 };
        if (cam.init !== W + 'x' + H) cam = { ...target, init: W + 'x' + H };
        const e = reduce ? 1 : 0.08;
        cam.x += (target.x - cam.x) * e;
        cam.y += (target.y - cam.y) * e;
        cam.z += (target.z - cam.z) * e;
        growNow += (S.grow - growNow) * (reduce ? 1 : 0.06);
        c.fillStyle = '#1E1E1E';
        for (let y = 22; y < H; y += 22) for (let x = 22; x < W; x += 22) c.fillRect(x, y, 1.3, 1.3);
        const dim = !!(S.marks || S.paper);
        c.save();
        c.translate(MX, MY);
        c.scale(cam.z, cam.z);
        c.translate(-cam.x * W, -cam.y * H);
        const a = dim ? 0.18 : 1;
        c.globalAlpha = a * Math.min(1, 0.15 + growNow) * 0.9;
        c.drawImage(terrainFor(W, H, sx, sy), 0, 0, W, H);
        const hl = S.hl ? FOCUS.i : -1;
        c.globalAlpha = a * 0.14;
        for (let i = 0; i < SM.pts.length; i += 7) {
            const p = SM.pts[i];
            if (p.t > growNow || (hl >= 0 && p.ci !== hl)) continue;
            const G = (14 + (i % 9) * 3.2) / Math.sqrt(cam.z);
            c.drawImage(sprites[p.p], sx(p.x) - G, sy(p.y) - G, G * 2, G * 2);
        }
        const R = Math.max(0.6, 1.5 / Math.sqrt(cam.z));
        if (hl >= 0) {
            c.globalAlpha = 0.7;
            c.fillStyle = '#3A3A3A';
            for (const p of SM.pts) {
                if (p.ci === hl || p.t > growNow) continue;
                c.fillRect(sx(p.x) - R, sy(p.y) - R, R * 2, R * 2);
            }
        }
        c.globalAlpha = a * 0.72;
        for (let q = 0; q < 3; q++) {
            c.fillStyle = PC[q];
            for (const p of SM.pts) {
                if (p.p !== q || p.t > growNow || (hl >= 0 && p.ci !== hl)) continue;
                c.fillRect(sx(p.x) - R, sy(p.y) - R, R * 2, R * 2);
            }
        }
        c.globalAlpha = 1;
        if (S.video) {
            c.strokeStyle = INK;
            c.lineWidth = 1.5 / cam.z;
            c.beginPath();
            c.arc(sx(VID.x), sy(VID.y), 7 / cam.z, 0, 6.283);
            c.stroke();
        }
        c.restore();
        if (S.video) {
            const cw = Math.min(300, W - 32),
                X = phone ? 16 : W - cw - 48,
                Y = phone ? pad.t : H - 200;
            c.fillStyle = '#000';
            c.strokeStyle = '#2E2E2E';
            c.beginPath();
            c.roundRect(X, Y, cw, 110, 22);
            c.fill();
            c.stroke();
            c.fillStyle = MUTE;
            c.font = '500 11px "Geist Mono", monospace';
            spacing(c, '1.2px');
            c.fillText('EXAMPLE · YOUTUBE', X + 18, Y + 26);
            spacing(c, '0px');
            c.fillStyle = INK;
            c.font = '600 16px Geist, sans-serif';
            c.fillText(capLetter(FOCUS.label), X + 18, Y + 54);
            c.fillStyle = SOFT;
            c.font = '500 13px "Geist Mono", monospace';
            c.fillText('Watched 14 Mar 2023 · 23:41', X + 18, Y + 82);
        }
        if (S.years) {
            const y0 = phone ? H - pad.b + 18 : H - 80,
                x0 = pad.l,
                x1 = W - pad.r;
            c.strokeStyle = INK;
            c.lineWidth = 2;
            c.beginPath();
            c.moveTo(x0, y0);
            c.lineTo(x1, y0);
            c.stroke();
            c.font = '500 11px "Geist Mono", monospace';
            c.textAlign = 'center';
            YEARS.forEach((yr, i) => {
                const x = x0 + (i * (x1 - x0)) / (YEARS.length - 1);
                c.fillStyle = INK;
                c.beginPath();
                c.arc(x, y0, i === 0 || i === YEARS.length - 1 ? 6 : 2.2, 0, 6.283);
                c.fill();
                c.fillStyle = MUTE;
                c.fillText(String(yr), x, y0 + 22);
            });
            c.textAlign = 'left';
        }
        if (S.marks) {
            if (marksNow === null) marksNow = S.marks;
            marksNow += (S.marks - marksNow) * (reduce ? 1 : 0.12);
            const shown = Math.round(marksNow);
            const AW = W - pad.l - pad.r,
                AH = H - pad.t - pad.b;
            const cols = 9,
                rows = 3,
                px = Math.max(3, Math.min(7, Math.floor(Math.min((AW * 0.8) / (cols * 7), (AH * 0.6) / (rows * 11))))),
                cw = px * 7,
                ch = px * 11;
            const x0 = Math.round(MX - (cols * cw - 2 * px) / 2),
                y0 = Math.round(MY - (rows * ch - 3 * px) / 2);
            for (let i = 0; i < 27; i++) {
                const gx = x0 + (i % cols) * cw,
                    gy = y0 + Math.floor(i / cols) * ch;
                c.fillStyle = i < shown ? INK : '#3A3A3A';
                for (let rr = 0; rr < FIGURE.length; rr++)
                    for (let q = 0; q < 5; q++) if (FIGURE[rr][q] === 'X') c.fillRect(gx + q * px, gy + rr * px, px - 0.5, px - 0.5);
            }
        } else marksNow = null;
        if (S.paper) {
            const cw = Math.min(380, W - 32),
                X = MX - cw / 2,
                Y = MY - 110;
            c.fillStyle = '#000';
            c.strokeStyle = '#2E2E2E';
            c.beginPath();
            c.roundRect(X, Y, cw, 220, 26);
            c.fill();
            c.stroke();
            c.fillStyle = MUTE;
            c.font = '500 11px "Geist Mono", monospace';
            spacing(c, '1.2px');
            c.fillText('ARXIV · 2504.16615', X + 22, Y + 34);
            spacing(c, '0px');
            c.fillStyle = INK;
            c.font = '400 30px Gridular, "Geist Mono", monospace';
            c.fillText('Algorithmic', X + 22, Y + 86);
            c.fillText('Mirror', X + 22, Y + 122);
            c.fillStyle = SOFT;
            c.font = '500 13px Geist, sans-serif';
            c.fillText('Kondo, Dunnell, Xiao, Zhao, Rocher', X + 22, Y + 164);
            c.fillText('CHI 2025 workshop', X + 22, Y + 186);
        }
        raf = requestAnimationFrame(frame);
    }
    const fontsReady: Promise<unknown> = (document as Document & { fonts?: FontFaceSet }).fonts?.ready ?? Promise.resolve();
    fontsReady.then(() => {
        if (!stopped) raf = requestAnimationFrame(frame);
    });
    return () => {
        stopped = true;
        cancelAnimationFrame(raf);
    };
}

/* ------------------------------------------------------------------ */
/* Home: a small sample-map preview per mirror tile.                   */
/* ------------------------------------------------------------------ */

const PREVIEWS = new Map<number, ReturnType<typeof makeMap>>();

/**
 * Draws the landing's sample-map look into a tile preview, seeded by the
 * dataset id so each tile keeps its own picture. It is an illustration of
 * a mirror, not the dataset's own map (the list API carries no points), so
 * it carries no cluster names. `grow` < 1 draws a mirror still building;
 * null draws the empty dot grid (failed or no mirror).
 */
export function drawTilePreview(cv: HTMLCanvasElement, seed: number, grow: number | null) {
    const r = cv.getBoundingClientRect(),
        d = dpr();
    if (!r.width || !r.height) return;
    const W = r.width,
        H = r.height;
    cv.width = Math.round(W * d);
    cv.height = Math.round(H * d);
    const c = cv.getContext('2d');
    if (!c) return;
    c.setTransform(d, 0, 0, d, 0, 0);
    c.clearRect(0, 0, W, H);
    c.fillStyle = '#232323';
    for (let y = 18; y < H; y += 18) for (let x = 18; x < W; x += 18) c.fillRect(x, y, 1.2, 1.2);
    if (grow === null) return;
    let SMp = PREVIEWS.get(seed);
    if (!SMp) {
        SMp = makeMap(97 + ((seed * 7919) % 2147483000), 0.45 + ((seed * 37) % 55) / 100);
        PREVIEWS.set(seed, SMp);
    }
    const SMx = SMp;
    const pad = { l: 20, r: 20, t: 20, b: 20 };
    const rot = (seed % 7) * 0.9;
    const ca = Math.cos(rot),
        sa = Math.sin(rot);
    const rx = (x: number, y: number) => x * ca - y * sa;
    const ry = (x: number, y: number) => x * sa + y * ca;
    const xs = SMx.pts.map((p) => rx(p.x, p.y)).sort((a, b) => a - b);
    const ys = SMx.pts.map((p) => ry(p.x, p.y)).sort((a, b) => a - b);
    const Q = (a: number[], f: number) => a[Math.floor(f * (a.length - 1))];
    const B = { x0: Q(xs, 0.01), x1: Q(xs, 0.99), y0: Q(ys, 0.01), y1: Q(ys, 0.99) };
    const sx = (x: number) => pad.l + ((x - B.x0) / (B.x1 - B.x0)) * (W - pad.l - pad.r);
    const sy = (y: number) => pad.t + ((B.y1 - y) / (B.y1 - B.y0)) * (H - pad.t - pad.b);
    if (grow >= 1) {
        // the dotted density terrain, as on the landing
        const step = 8,
            nx = Math.ceil(W / step) + 1,
            ny = Math.ceil(H / step) + 1,
            f = new Float32Array(nx * ny),
            bw = Math.min(W, H) * 0.05,
            rr = Math.ceil((bw * 2.5) / step);
        for (let k = 0; k < SMx.pts.length; k += 2) {
            const p = SMx.pts[k],
                px = sx(rx(p.x, p.y)),
                py = sy(ry(p.x, p.y)),
                cx = Math.round(px / step),
                cy = Math.round(py / step);
            for (let j = Math.max(0, cy - rr); j <= Math.min(ny - 1, cy + rr); j++)
                for (let i = Math.max(0, cx - rr); i <= Math.min(nx - 1, cx + rr); i++) {
                    const dx = i * step - px,
                        dy = j * step - py;
                    f[j * nx + i] += Math.exp(-(dx * dx + dy * dy) / (2 * bw * bw));
                }
        }
        let mx = 0;
        for (let i = 0; i < f.length; i++) mx = Math.max(mx, f[i]);
        c.save();
        c.globalAlpha = 0.85;
        c.strokeStyle = 'rgba(255,255,255,.3)';
        c.lineWidth = 1.2;
        c.setLineDash([1.2, 4.4]);
        c.lineCap = 'round';
        const seg: Seg = (a, b) => {
            c.moveTo(a[0], a[1]);
            c.lineTo(b[0], b[1]);
        };
        for (const t of [0.03, 0.08, 0.16, 0.3, 0.5, 0.75]) {
            const L = t * mx;
            c.beginPath();
            for (let j = 0; j < ny - 1; j++)
                for (let i = 0; i < nx - 1; i++)
                    cell(f[j * nx + i], f[j * nx + i + 1], f[(j + 1) * nx + i + 1], f[(j + 1) * nx + i], L, i * step, j * step, step, seg);
            c.stroke();
        }
        c.restore();
    }
    const R = W < 420 ? 0.65 : 0.8;
    c.globalAlpha = grow >= 1 ? 0.8 : 0.6;
    for (let q = 0; q < 3; q++) {
        c.fillStyle = PC[q];
        for (const p of SMx.pts) {
            if (p.p !== q || p.t > grow) continue;
            c.fillRect(sx(rx(p.x, p.y)) - R, sy(ry(p.x, p.y)) - R, R * 2, R * 2);
        }
    }
    c.globalAlpha = 1;
}

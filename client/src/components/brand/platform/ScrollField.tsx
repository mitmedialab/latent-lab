'use client';

import { useEffect, useRef } from 'react';

import {
    llClusters,
    llDrawContours,
    llFitCanvas,
    llNoise2D,
    llPalette,
    llPoints,
    llRng,
    llWatchVisible,
    type LLTheme,
} from '@/lib/brand/platform/landscape';

/**
 * The landing's latent-landscape canvas (hero and Join sections), from the
 * design handoff's `ScrollField`:
 *   · a timeline cursor sweeps 0→1 and back (~28 s per direction); each point
 *     has a `born` year, fades in once the cursor reaches it and greys out
 *     once it has aged past the active window — the engine's two-handle year
 *     scrubber, abstracted;
 *   · real iso-lines (marching squares) over an elevation field of
 *     anisotropic cluster gaussians weighted by how many of each cluster's
 *     points are active, plus slow value noise so the lines wander;
 *   · clusters drift and bounce inside the frame; points breathe ±1.1 px.
 * Fully autonomous — the handoff keeps scroll coupling (`reactive`) off.
 * Transparent canvas, so the section background shows through in both
 * themes; drawing pauses while off-screen.
 */
export default function ScrollField({
    density = 720,
    clusterCount = 7,
    seed = 71,
    showContours = true,
    intensity = 1,
    reactive = false,
    theme,
}: {
    density?: number;
    clusterCount?: number;
    seed?: number;
    showContours?: boolean;
    intensity?: number;
    reactive?: boolean;
    theme: LLTheme;
}) {
    const ref = useRef<HTMLCanvasElement>(null);

    useEffect(() => {
        const cvs = ref.current;
        const ctx = cvs?.getContext('2d');
        if (!cvs || !ctx) return;
        const dark = theme !== 'light';
        const colors = llPalette(theme);
        const grayCol = dark ? 'rgba(255,255,255,0.28)' : 'rgba(20,18,14,0.26)';
        const contourCol = dark ? 'rgba(255,255,255,0.30)' : 'rgba(20,18,14,0.15)';
        const noise = llNoise2D(seed * 7 + 1);
        const rnd = llRng(seed);
        const clusters = llClusters(rnd, clusterCount, colors);
        const pts = llPoints(rnd, clusters, density);
        const tot = new Float32Array(clusters.length);
        for (const p of pts) tot[p.ci]++;
        let lastTop: number | null = null;
        let lastLeft = 0;
        let tl = 0.62;
        let tlDir = 1;
        let vis = true;
        let raf = 0;
        const unwatch = llWatchVisible(cvs, (v) => {
            vis = v;
            lastTop = null;
        });
        const draw = () => {
            raf = requestAnimationFrame(draw);
            if (!vis) return;
            const r = llFitCanvas(cvs, ctx);
            const w = cvs.clientWidth;
            const h = cvs.clientHeight;
            const S = h;
            const t = performance.now() / 1000;
            ctx.clearRect(0, 0, w, h);
            // Motion → impulse, only when `reactive`; normalised to canvas pixels.
            if (lastTop === null) {
                lastTop = r.top;
                lastLeft = r.left;
            }
            const k = h / Math.max(1, r.height);
            const dyl = reactive ? (r.top - lastTop) * k : 0;
            const dxl = reactive ? (r.left - lastLeft) * k : 0;
            lastTop = r.top;
            lastLeft = r.left;
            // Timeline sweeps on a loop; when reactive, scrolling scrubs it too.
            tl += 0.0006 * tlDir - (dyl / h) * 0.3;
            if (tl > 1) {
                tl = 1;
                tlDir = -1;
            }
            if (tl < 0) {
                tl = 0;
                tlDir = 1;
            }
            const lim = h * 0.25;
            for (const c of clusters) {
                c.x += c.vx;
                c.y += c.vy;
                if (c.x < 0.08 || c.x > 0.92) c.vx *= -1;
                if (c.y < 0.1 || c.y > 0.9) c.vy *= -1;
                c.shift = Math.max(-lim, Math.min(lim, c.shift * 0.95 - dyl * c.par * 1.6));
            }
            // Pass 1 — physics + active counts per cluster.
            const act = new Float32Array(clusters.length);
            for (const p of pts) {
                p.vy += -dyl * 0.1 * p.depth;
                p.vx += -dxl * 0.1 * p.depth - dyl * 0.04 * p.lat;
                p.vx += -p.px * 0.05;
                p.vy += -p.py * 0.05;
                p.vx *= 0.86;
                p.vy *= 0.86;
                p.px = Math.max(-lim, Math.min(lim, p.px + p.vx));
                p.py = Math.max(-lim, Math.min(lim, p.py + p.vy));
                const age = tl - p.born;
                p.a = age < 0 ? 0 : Math.min(1, age / 0.03);
                p.g = Math.min(1, Math.max(0, (age - 0.55) / 0.1));
                if (p.a > 0) act[p.ci] += p.a * (1 - p.g);
            }
            if (showContours) {
                const field = clusters.map((c, i) => ({
                    cx: c.x * w,
                    cy: c.y * h + c.shift,
                    sx: c.r * S * c.sx * 0.7,
                    sy: c.r * S * c.sy * 0.7,
                    cos: c.cos,
                    sin: c.sin,
                    wk: Math.max(0.05, act[i] / tot[i]),
                }));
                llDrawContours(ctx, { w, h, field, noise, t: t * 0.04, color: contourCol, cell: Math.max(10, w / 120) });
            }
            // Pass 2 — points: colour for the active window, grey once they age out.
            for (const p of pts) {
                if (p.a <= 0) continue;
                const c = clusters[p.ci];
                const x = c.x * w + p.ox * S + p.px + Math.sin(t * 0.9 + p.phase) * 1.1;
                const y = c.y * h + c.shift + p.oy * S + p.py + Math.cos(t * 0.7 + p.phase) * 1.1;
                const sz = p.size * (1 - 0.3 * p.g);
                if (p.g < 1) {
                    ctx.globalAlpha = p.a * (1 - p.g) * 0.92 * intensity;
                    ctx.fillStyle = c.color;
                    ctx.beginPath();
                    ctx.arc(x, y, sz, 0, 6.283);
                    ctx.fill();
                }
                if (p.g > 0) {
                    ctx.globalAlpha = p.a * p.g * intensity;
                    ctx.fillStyle = grayCol;
                    ctx.beginPath();
                    ctx.arc(x, y, sz, 0, 6.283);
                    ctx.fill();
                }
            }
            ctx.globalAlpha = 1;
        };
        draw();
        return () => {
            cancelAnimationFrame(raf);
            unwatch();
        };
    }, [density, clusterCount, seed, showContours, intensity, theme, reactive]);

    return (
        <canvas
            ref={ref}
            aria-hidden="true"
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block' }}
        />
    );
}

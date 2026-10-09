'use client';

import React, { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';

import {
    llDrawContours,
    llFitCanvas,
    llLerp,
    llNoise2D,
    llPalette,
    llRng,
    llRoundRect,
    llSeg,
    llSstep,
    llWatchVisible,
    type LLTheme,
} from '@/lib/brand/platform/landscape';
import { useLanding } from '../AudienceContext';
import DotLogo from '../DotLogo';
import {
    LL_CHIPS, LL_DATASET, LL_DEMO_H, LL_DEMO_W, LL_GEN, LL_GEN_AT, LL_GROUPS, LL_LABELS, LL_MAP, LL_MAP_LEVELS,
    LL_QUERY, LL_SEL_A, LL_SEL_B, LL_SUMMARY, LL_SUMMARY_Q, type LabelRow, type Selection,
} from './content';

/**
 * The three investigation demos — the landing's MultiDataset,
 * LandscapeEvolution and IdeaSynthesis recordings rebuilt as live engine
 * views (design handoff v2, `screen-research-demos.jsx`). Each renders at a
 * fixed 1100 × 688 and is scaled to its column; the canvas draws at 30 fps
 * and pauses off-screen, and the DOM chrome (badges, slider handles, typed
 * text) updates at 10 Hz from the same loop clock.
 */

/* --- tokens (the landing's CSS variables, see tokens.css) ------------- */

const LL = {
    bg: 'var(--ll-bg)',
    canvas: 'var(--ll-canvas)',
    panel: 'var(--ll-panel)',
    panelHi: 'var(--ll-panel-hi)',
    line: 'var(--ll-line)',
    lineHi: 'var(--ll-line-hi)',
    ink: 'var(--ll-ink)',
    ink2: 'var(--ll-ink2)',
    mute: 'var(--ll-mute)',
    muteDim: 'var(--ll-mute-dim)',
    invertBg: 'var(--ll-invert-bg)',
    invertFg: 'var(--ll-invert-fg)',
    ok: 'var(--ll-ok)',
    glass: 'var(--ll-glass)',
    rail: 'var(--ll-rail)',
    fieldTrack: 'var(--ll-field-track)',
    fieldFill: 'var(--ll-field-fill)',
    sans: 'var(--ll-sans)',
    mono: 'var(--ll-mono)',
};

/* --- timing (shared by canvas + DOM) ---------------------------------- */

function evoRange(ph: number) {
    let hi = 2023;
    let lo = 1984;
    if (ph < 0.3) hi = llLerp(2023, 2012, llSeg(ph, 0.1, 0.3));
    else if (ph < 0.4) hi = 2012;
    else if (ph < 0.5) hi = llLerp(2012, 2023, llSeg(ph, 0.4, 0.5));
    if (ph >= 0.55 && ph < 0.72) lo = llLerp(1984, 2009, llSeg(ph, 0.55, 0.72));
    else if (ph >= 0.72 && ph < 0.82) lo = 2009;
    else if (ph >= 0.82 && ph < 0.92) lo = llLerp(2009, 1984, llSeg(ph, 0.82, 0.92));
    return { lo, hi };
}
function multiState(ph: number) {
    return {
        ds: llSstep(0.14, 0.22, ph), // colour by dataset
        b: llSstep(0.2, 0.34, ph), // Microsoft Research lands
        zoom: llSeg(ph, 0.36, 0.5) * (1 - llSeg(ph, 0.6, 0.72)), // into the AI region and back
        c: llSstep(0.7, 0.8, ph), // E14 Portfolio lands
        menu: (ph > 0.12 && ph < 0.36) || (ph > 0.66 && ph < 0.84),
        fade: ph > 0.95 ? 1 - (ph - 0.95) / 0.05 : 1,
    };
}
function synthState(ph: number) {
    return {
        q: llSstep(0.08, 0.18, ph),
        summarizing: ph > 0.16 && ph < 0.24,
        summarized: ph >= 0.24,
        zoom: llSeg(ph, 0.2, 0.3),
        chips: llSstep(0.27, 0.42, ph),
        panels: ph > 0.38,
        selA: ph > 0.4,
        selB: ph > 0.52,
        generating: ph > 0.62 && ph < 0.72,
        gen: llSstep(0.72, 0.78, ph),
        typing: llSstep(0.76, 0.95, ph),
        fade: ph > 0.97 ? 1 - (ph - 0.97) / 0.03 : 1,
    };
}

function useLoopPhase(t0: number, period: number) {
    const [ph, setPh] = useState(0);
    useEffect(() => {
        const id = window.setInterval(() => setPh(((performance.now() - t0) / period) % 1), 100);
        return () => window.clearInterval(id);
    }, [t0, period]);
    return ph;
}

/* --- map data ------------------------------------------------------------ */

interface MapPoint { k: number; x: number; y: number; color: string; year: number; size: number; a: number }
interface OverlayPoint { x: number; y: number; size: number }

function buildMap(seed: number, colors: string[]) {
    const rnd = llRng(seed);
    const k = LL_DEMO_H / LL_DEMO_W;
    const clusters = LL_MAP.map(([x, y, r, era, ci]) => ({ x, y, r, era, ci, color: colors[ci] }));
    const area = clusters.reduce((s, c) => s + c.r * c.r, 0);
    const pts: MapPoint[] = [];
    clusters.forEach((c, ki) => {
        const n = Math.round((2600 * c.r * c.r) / area);
        for (let i = 0; i < n; i++) {
            const a = rnd() * 6.283;
            const rr = Math.pow(rnd(), 1.3) * c.r;
            pts.push({
                k: ki,
                x: c.x + Math.cos(a) * rr * 1.25 * k,
                y: c.y + Math.sin(a) * rr,
                color: rnd() < 0.22 ? colors[Math.floor(rnd() * colors.length)] : c.color,
                year: Math.max(1984, Math.min(2023, 1984 + c.era * 39 + (rnd() + rnd() - 1) * 14)),
                size: 4 + rnd() * 3,
                a: 1,
            });
        }
    });
    return { clusters, pts };
}
function buildOverlay(seed: number, clusters: ReturnType<typeof buildMap>['clusters'], idxs: number[], n: number, spread: number) {
    const rnd = llRng(seed);
    const k = LL_DEMO_H / LL_DEMO_W;
    const pts: OverlayPoint[] = [];
    for (let i = 0; i < n; i++) {
        const c = clusters[idxs[Math.floor(rnd() * idxs.length)]];
        const a = rnd() * 6.283;
        const rr = Math.pow(rnd(), 1.1) * c.r * spread;
        pts.push({ x: c.x + Math.cos(a) * rr * 1.25 * k, y: c.y + Math.sin(a) * rr, size: 4 + rnd() * 2.5 });
    }
    return pts;
}
/** One soft radial sprite per colour. */
function makeSprite(color: string) {
    const R = 32;
    const c = document.createElement('canvas');
    c.width = c.height = R * 2;
    const g = c.getContext('2d')!;
    const grd = g.createRadialGradient(R, R, 0, R, R, R);
    grd.addColorStop(0, color + 'ff');
    grd.addColorStop(0.35, color + 'cc');
    grd.addColorStop(0.6, color + '26');
    grd.addColorStop(1, color + '00');
    g.fillStyle = grd;
    g.fillRect(0, 0, R * 2, R * 2);
    return c;
}

type Mode = 'overlay' | 'evolution' | 'synthesis';

/* --- canvas ---------------------------------------------------------------- */

function DemoCanvas({ mode, t0, period, theme, shared }: { mode: Mode; t0: number; period: number; theme: LLTheme; shared?: { count: number } }) {
    const ref = useRef<HTMLCanvasElement>(null);
    useEffect(() => {
        const cvs = ref.current;
        const ctx = cvs?.getContext('2d');
        if (!cvs || !ctx) return;
        const dark = theme !== 'light';
        const colors = llPalette(theme);
        const ink = dark ? '255,255,255' : '17,17,17';
        const bg = dark ? '#000' : '#efece4';
        const contourCol = dark ? 'rgba(255,255,255,0.38)' : 'rgba(20,18,14,0.32)';
        const sansFont = getComputedStyle(cvs).fontFamily || 'sans-serif';
        const noise = llNoise2D(5);
        const { clusters, pts } = buildMap(3, colors);
        const tot = new Float32Array(clusters.length);
        for (const p of pts) tot[p.k]++;
        const sprites: Record<string, HTMLCanvasElement> = {};
        const sp = (col: string) => sprites[col] || (sprites[col] = makeSprite(col));
        const dsCol = { ml: colors[2], ms: colors[6], e14: colors[3] };
        const msr = buildOverlay(11, clusters, [6, 5, 3, 4, 8, 20, 1], 900, 1.6);
        const e14 = buildOverlay(13, clusters, [10, 9, 15, 14, 11, 7], 220, 1.4);
        const genCol = dark ? '#5dd58f' : '#2e8a55';
        let vis = true;
        let frame = 0;
        let raf = 0;
        const unwatch = llWatchVisible(cvs, (v) => { vis = v; });
        const draw = () => {
            raf = requestAnimationFrame(draw);
            if (!vis || frame++ % 2) return;
            llFitCanvas(cvs, ctx);
            const W = cvs.clientWidth;
            const H = cvs.clientHeight;
            const t = performance.now() / 1000;
            const ph = ((performance.now() - t0) / period) % 1;
            ctx.fillStyle = bg;
            ctx.fillRect(0, 0, W, H);
            let cam = { cx: 0.5, cy: 0.5, s: 1 };
            let fade = 1;
            let range = { lo: 1984, hi: 2023 };
            const ms = mode === 'overlay' ? multiState(ph) : null;
            const ss = mode === 'synthesis' ? synthState(ph) : null;
            if (ms) { fade = ms.fade; cam = { cx: llLerp(0.5, 0.74, ms.zoom), cy: llLerp(0.5, 0.41, ms.zoom), s: llLerp(1, 2.6, ms.zoom) }; }
            if (ss) { fade = ss.fade; cam = { cx: llLerp(0.5, 0.58, ss.zoom), cy: llLerp(0.5, 0.57, ss.zoom), s: llLerp(1, 2.4, ss.zoom) }; }
            if (mode === 'evolution') range = evoRange(ph);
            const proj = (x: number, y: number): [number, number] => [W / 2 + (x - cam.cx) * W * cam.s, H / 2 + (y - cam.cy) * H * cam.s];
            // visibility + per-cluster weights
            const wk = new Float32Array(clusters.length);
            let visible = 0;
            for (const p of pts) {
                p.a = mode === 'evolution' ? llSstep(range.lo - 2, range.lo + 1, p.year) * (1 - llSstep(range.hi - 1, range.hi + 2, p.year)) : 1;
                wk[p.k] += p.a;
                visible += p.a;
            }
            ctx.save();
            ctx.translate(W / 2, H / 2);
            ctx.scale(cam.s, cam.s);
            ctx.translate(-cam.cx * W, -cam.cy * H);
            // points — soft sprites, alpha-blended (not additive) so overlaps don't bloom
            ctx.globalCompositeOperation = 'source-over';
            const baseA = (dark ? 0.62 : 0.6) * fade;
            const ds = ms ? ms.ds : 0;
            const blit = (col: string, x: number, y: number, s: number, a: number) => {
                if (a <= 0.01) return;
                ctx.globalAlpha = a;
                ctx.drawImage(sp(col), x * W - s, y * H - s, s * 2, s * 2);
            };
            for (const p of pts) {
                if (p.a <= 0.01) continue;
                if (ds < 1) blit(p.color, p.x, p.y, p.size, p.a * baseA * (1 - ds));
                if (ds > 0) blit(dsCol.ml, p.x, p.y, p.size, p.a * baseA * ds);
            }
            if (ms) {
                for (const p of msr) blit(dsCol.ms, p.x, p.y + (1 - ms.b) * 0.03, p.size, ms.b * baseA);
                for (const p of e14) blit(dsCol.e14, p.x, p.y + (1 - ms.c) * 0.03, p.size, ms.c * baseA);
            }
            // contours — dense iso-lines over the glow, fading out as we zoom in
            const cA = (1 - llSstep(1.3, 1.9, cam.s)) * fade;
            if (cA > 0.02) {
                ctx.globalAlpha = cA;
                const field = clusters.map((c, i) => ({ cx: c.x * W, cy: c.y * H, sx: c.r * H * 0.55 * 1.25, sy: c.r * H * 0.55, cos: 1, sin: 0, wk: tot[i] ? wk[i] / tot[i] : 0 }));
                llDrawContours(ctx, { w: W, h: H, field, noise, t: t * 0.015, color: contourCol, cell: 10, warp: 0.05, levels: LL_MAP_LEVELS, lineWidth: 1 / cam.s });
            }
            ctx.restore();
            // labels — screen space, projected through the camera
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            const labels = (set: LabelRow[], alpha: number) => {
                if (alpha <= 0.02) return;
                ctx.shadowColor = bg;
                ctx.shadowBlur = 10;
                ctx.fillStyle = `rgba(${ink},0.95)`;
                ctx.globalAlpha = alpha * fade;
                for (const [text, x, y, small] of set) {
                    const [px, py] = proj(x, y);
                    if (px < -80 || px > W + 80 || py < -10 || py > H + 10) continue;
                    ctx.font = `500 ${small ? 14 : 22}px ${sansFont}`;
                    ctx.fillText(text, px, py);
                }
                ctx.shadowBlur = 0;
            };
            const zoomed = llSstep(1.2, 1.8, cam.s);
            if (mode === 'evolution') {
                const wE = llSstep(2020, 2013, range.hi);
                const wR = llSstep(1988, 2006, range.lo);
                labels(LL_LABELS.base, 1 - Math.max(wE, wR));
                labels(LL_LABELS.early, wE);
                labels(LL_LABELS.recent, wR);
            } else labels(LL_LABELS.base, 1 - zoomed);
            if (ms) labels(LL_LABELS.ai, llSstep(1.6, 2.4, cam.s));
            if (ss && ss.chips > 0) {
                ctx.font = `500 12px ${sansFont}`;
                LL_CHIPS.forEach(([text, x, y, ci], i) => {
                    const a = Math.min(1, Math.max(0, (ss.chips - i * 0.05) / 0.4));
                    if (a <= 0) return;
                    const [px, py] = proj(x, y);
                    const w = ctx.measureText(text).width + 16;
                    ctx.globalAlpha = a * fade;
                    ctx.fillStyle = colors[ci];
                    llRoundRect(ctx, px - w / 2, py - 11, w, 22, 3);
                    ctx.fill();
                    if ((i === 0 && ss.selA) || (i === 1 && ss.selB)) {
                        ctx.strokeStyle = `rgba(${ink},0.95)`;
                        ctx.lineWidth = 1.5;
                        ctx.stroke();
                    }
                    ctx.fillStyle = dark ? '#0a0a0a' : '#ffffff';
                    ctx.fillText(text, px, py + 0.5);
                });
                if (ss.gen > 0) {
                    const [gx, gy] = proj(LL_GEN_AT[0], LL_GEN_AT[1]);
                    const ring = llSstep(0.72, 0.9, ph);
                    ctx.globalAlpha = (1 - ring) * 0.8 * fade;
                    ctx.strokeStyle = genCol;
                    ctx.lineWidth = 1.5;
                    ctx.beginPath();
                    ctx.arc(gx, gy, 8 + ring * 60, 0, 6.283);
                    ctx.stroke();
                    ctx.globalAlpha = ss.gen * fade;
                    ctx.fillStyle = dark ? '#fff' : '#111';
                    ctx.shadowColor = genCol;
                    ctx.shadowBlur = 16;
                    ctx.beginPath();
                    ctx.arc(gx, gy, 7 * ss.gen, 0, 6.283);
                    ctx.fill();
                    ctx.shadowBlur = 0;
                    ctx.strokeStyle = genCol;
                    ctx.lineWidth = 2;
                    ctx.beginPath();
                    ctx.arc(gx, gy, 10 * ss.gen, 0, 6.283);
                    ctx.stroke();
                    const text = 'Building an Intelligent Emotion Recognition System…';
                    const w = ctx.measureText(text).width + 16;
                    ctx.fillStyle = genCol;
                    llRoundRect(ctx, gx - w / 2, gy - 38, w, 22, 3);
                    ctx.fill();
                    ctx.fillStyle = '#0a0a0a';
                    ctx.fillText(text, gx, gy - 27);
                }
            }
            ctx.globalAlpha = 1;
            if (shared) shared.count = Math.round((visible / pts.length) * LL_DATASET.items);
        };
        draw();
        return () => {
            cancelAnimationFrame(raf);
            unwatch();
        };
    }, [mode, t0, period, theme, shared]);
    return (
        <canvas
            ref={ref}
            aria-hidden="true"
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block', fontFamily: LL.sans }}
        />
    );
}

/* --- frame + app chrome ----------------------------------------------------- */

function DemoFrame({ caption, children }: { caption: string; children: ReactNode }) {
    const ref = useRef<HTMLDivElement>(null);
    const [scale, setScale] = useState(0.56);
    useEffect(() => {
        const el = ref.current;
        if (!el) return;
        const fit = () => setScale(el.clientWidth / LL_DEMO_W);
        fit();
        if (typeof ResizeObserver === 'undefined') return;
        const ro = new ResizeObserver(fit);
        ro.observe(el);
        return () => ro.disconnect();
    }, []);
    return (
        <div>
            <div
                ref={ref}
                role="img"
                aria-label={caption}
                style={{ position: 'relative', width: '100%', aspectRatio: `${LL_DEMO_W} / ${LL_DEMO_H}`, borderRadius: 4, overflow: 'hidden', background: LL.canvas, border: `1px solid ${LL.lineHi}` }}
            >
                <div style={{ position: 'absolute', left: 0, top: 0, width: LL_DEMO_W, height: LL_DEMO_H, transform: `scale(${scale})`, transformOrigin: 'top left', background: LL.bg, color: LL.ink, fontFamily: LL.sans, display: 'flex', overflow: 'hidden' }}>
                    {children}
                </div>
            </div>
            <div style={{ marginTop: 10, fontFamily: LL.mono, fontSize: 10.5, color: LL.mute, letterSpacing: '0.14em', textTransform: 'uppercase' }}>{caption}</div>
        </div>
    );
}

// Inside the scaled frame Chromium paints a backdrop-filtered element's blur
// but drops its border and text unless the element has its own compositing
// layer — hence translateZ(0) beside every blur here.
const glass: CSSProperties = { border: `1px solid ${LL.line}`, borderRadius: 4, background: LL.glass, backdropFilter: 'blur(8px)', transform: 'translateZ(0)' };
const lbl: CSSProperties = { fontFamily: LL.mono, fontSize: 10, color: LL.mute, letterSpacing: '0.14em', textTransform: 'uppercase' };

const S = { width: 16, height: 16, viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', strokeWidth: 1.4, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const };
const Ico = {
    cursor: <svg {...S}><path d="M3 2 l5 12 l2-5 l5-2 z" /></svg>,
    hand: <svg {...S}><path d="M5 8V4a1 1 0 012 0v4M7 4a1 1 0 112 0v4M9 5a1 1 0 112 0v3M11 6a1 1 0 112 0v4c0 2-2 4-4 4s-4-1-4-3" /></svg>,
    lasso: <svg {...S}><path d="M8 3c3 0 5 1.5 5 4s-2 4-5 4-5-1.5-5-4M5 11c0 2-1 3-2 3" /></svg>,
    marquee: <svg {...S}><path d="M3 3h2M11 3h2M3 13h2M11 13h2M3 6v4M13 6v4" /></svg>,
    layers: <svg {...S}><path d="M8 2l6 3-6 3-6-3 6-3zM2 8l6 3 6-3M2 11l6 3 6-3" /></svg>,
    gear: <svg {...S}><circle cx="8" cy="8" r="2.2" /><path d="M8 2v1.5M8 12.5V14M2 8h1.5M12.5 8H14M4 4l1.1 1.1M10.9 10.9L12 12M12 4l-1.1 1.1M5.1 10.9L4 12" /></svg>,
    funnel: <svg {...S}><path d="M3 3h10l-4 5v4l-2 1V8z" /></svg>,
    sync: <svg {...S}><path d="M3 7a5 5 0 019-2M13 9a5 5 0 01-9 2M11 3v3h3M5 13v-3H2" /></svg>,
    magnet: <svg {...S}><path d="M3 4v5a5 5 0 0010 0V4h-3v5a2 2 0 01-4 0V4z" /></svg>,
    wand: <svg {...S}><path d="M3 13l8-8M9 3l1 1M12 6l1 1M6 6l1 1" /></svg>,
    doc: <svg {...S}><path d="M4 2h6l2 2v10H4zM6 6h4M6 9h4M6 12h3" /></svg>,
    download: <svg {...S}><path d="M8 2v8M5 7l3 3 3-3M3 13h10" /></svg>,
    send: <svg {...S}><path d="M2 8l12-5-5 12-2-5z" /></svg>,
    chevron: <svg {...S}><path d="M5 6l3 3 3-3" /></svg>,
    caret: <svg {...S}><path d="M6 5l3 3-3 3" /></svg>,
};

function ToolRail({ active }: { active: 'layers' | 'select' | 'wand' }) {
    const tools: Array<[string, ReactNode]> = [
        ['grid', <DotLogo key="grid" size={18} />], ['select', Ico.cursor], ['pan', Ico.hand], ['lasso', Ico.lasso], ['marq', Ico.marquee],
        ['layers', Ico.layers], ['cfg', Ico.gear], ['filter', Ico.funnel], ['sync', Ico.sync], ['link', Ico.magnet], ['wand', Ico.wand], ['log', Ico.doc], ['dl', Ico.download],
    ];
    return (
        <div style={{ width: 56, height: '100%', flexShrink: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '14px 0', gap: 4, borderRight: `1px solid ${LL.line}`, background: LL.rail }}>
            {tools.map(([id, svg]) => (
                <div key={id} style={{ width: 34, height: 34, borderRadius: 6, display: 'grid', placeItems: 'center', background: id === active ? LL.panelHi : 'transparent', border: id === active ? `1px solid ${LL.lineHi}` : '1px solid transparent', color: id === active ? LL.ink : LL.mute, opacity: id === active ? 1 : 0.78, margin: id === 'grid' ? '0 0 8px' : 0 }}>
                    {svg}
                </div>
            ))}
        </div>
    );
}

function DatasetBadge({ title, items }: { title: string; items: string }) {
    return (
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 12, padding: '8px 12px', borderRadius: 6, border: `1px solid ${LL.line}`, background: LL.glass, backdropFilter: 'blur(8px)', transform: 'translateZ(0)' }}>
            <div>
                <div style={{ fontFamily: LL.sans, fontSize: 13, color: LL.ink, fontWeight: 500 }}>{title}</div>
                <div style={{ fontFamily: LL.sans, fontSize: 10.5, color: LL.mute, marginTop: 2 }}>Items: {items}</div>
            </div>
            <div style={{ width: 18, height: 18, borderRadius: 9, border: `1px solid ${LL.ok}`, color: LL.ok, display: 'grid', placeItems: 'center' }}>
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M2 5l2 2 4-5" /></svg>
            </div>
        </div>
    );
}

function Seg({ options, active }: { options: string[]; active: string }) {
    return (
        <div style={{ display: 'inline-flex', border: `1px solid ${LL.line}`, borderRadius: 3, padding: 2, gap: 2 }}>
            {options.map((o) => (
                <span key={o} style={{ padding: '3px 9px', borderRadius: 2, fontFamily: LL.sans, fontSize: 11, background: o === active ? LL.panelHi : 'transparent', color: o === active ? LL.ink : LL.mute, transition: 'background .3s' }}>{o}</span>
            ))}
        </div>
    );
}

function Check({ on, label, meta }: { on: boolean; label: string; meta: string }) {
    return (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontFamily: LL.sans, fontSize: 11.5, padding: '4px 0' }}>
            <span style={{ width: 13, height: 13, borderRadius: 2, border: `1px solid ${on ? LL.ink : LL.lineHi}`, background: on ? LL.invertBg : 'transparent', color: LL.invertFg, display: 'grid', placeItems: 'center', flexShrink: 0, transition: 'background .3s' }}>
                {on && <svg width="9" height="9" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M2 5l2 2 4-5" /></svg>}
            </span>
            <span style={{ flex: 1, color: on ? LL.ink : LL.ink2 }}>{label}</span>
            <span style={{ fontFamily: LL.mono, fontSize: 10, color: LL.mute }}>{meta}</span>
        </div>
    );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
    return (
        <div style={glass}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '7px 10px', borderBottom: `1px solid ${LL.line}` }}>
                {Ico.caret}
                <span style={{ fontFamily: LL.sans, fontSize: 12.5, fontWeight: 500, color: LL.ink }}>{title}</span>
            </div>
            <div style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>{children}</div>
        </div>
    );
}

/** Top-left: active datasets + the "Add or Remove Datasets" menu. */
function Datasets({ sets, menu, rows }: { sets: Array<[string, string, boolean]>; menu?: boolean; rows?: Array<[string, string, boolean]> }) {
    return (
        <div style={{ position: 'absolute', top: 14, left: 14, display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'flex-start' }}>
            <div style={{ display: 'flex', gap: 8 }}>
                {sets.map(([title, items, on]) => (
                    <div key={title} style={{ opacity: on ? 1 : 0, transform: `translateY(${on ? 0 : -4}px)`, transition: 'opacity .4s, transform .4s' }}>
                        <DatasetBadge title={title} items={items} />
                    </div>
                ))}
            </div>
            {rows && (
                <div style={{ ...glass, width: 260, padding: '8px 12px', opacity: menu ? 1 : 0, transform: `translateY(${menu ? 0 : -6}px)`, transition: 'opacity .35s, transform .35s', pointerEvents: 'none' }}>
                    <div style={{ ...lbl, display: 'flex', justifyContent: 'space-between', paddingBottom: 6, borderBottom: `1px solid ${LL.line}` }}>Add or Remove Datasets {Ico.chevron}</div>
                    {rows.map(([n, k, on]) => <Check key={n} on={on} label={n} meta={k} />)}
                </div>
            )}
        </div>
    );
}

/** Top-right: chat (Semantic / Keyword), Summarize View and its summary. */
function Chat({ query, summary, summarizing }: { query?: string; summary: string; summarizing?: boolean }) {
    return (
        <div style={{ position: 'absolute', top: 14, right: 14, display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 8, width: 390 }}>
            <div style={{ ...glass, display: 'flex', alignItems: 'center', width: '100%' }}>
                <div style={{ display: 'flex', padding: 4, gap: 2, borderRight: `1px solid ${LL.line}` }}>
                    {['Semantic', 'Keyword'].map((m, i) => (
                        <span key={m} style={{ padding: '4px 8px', borderRadius: 3, fontFamily: LL.sans, fontSize: 11, background: i === 0 ? LL.panelHi : 'transparent', color: i === 0 ? LL.ink : LL.mute }}>{m}</span>
                    ))}
                </div>
                <div style={{ flex: 1, minWidth: 0, padding: '6px 10px', fontFamily: LL.sans, fontSize: 12, color: query ? LL.ink : LL.muteDim, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{query || 'What ideas are you looking for?'}</div>
                <div style={{ padding: '6px 10px', color: LL.mute, display: 'flex' }}>{Ico.send}</div>
            </div>
            <div style={{ ...glass, width: '100%', padding: '9px 12px', display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <span style={lbl}>Summarize View</span>
                    <span style={{ ...lbl, color: summarizing ? LL.ok : LL.mute }}>{summarizing ? '● generating' : 'ready'}</span>
                </div>
                <div style={{ fontFamily: LL.sans, fontSize: 11, lineHeight: 1.45, color: LL.ink2, minHeight: 64, opacity: summarizing ? 0.35 : 1, transition: 'opacity .4s' }}>{summary}</div>
            </div>
        </div>
    );
}

function Legend({ by, options = ['Cluster', 'Group'], rows }: { by: string; options?: string[]; rows: Array<[string, string]> }) {
    return (
        <div style={{ ...glass, position: 'absolute', right: 14, bottom: 60, width: 250, padding: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontFamily: LL.sans, fontSize: 11, color: LL.mute }}>Color by</span>
                <Seg options={options} active={by} />
            </div>
            <div style={{ display: 'flex', gap: 8, fontFamily: LL.sans, fontSize: 11, color: LL.mute }}><span style={{ color: LL.ink2 }}>show all</span><span>hide all</span></div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {rows.map(([name, color]) => (
                    <div key={name} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span style={{ width: 9, height: 9, borderRadius: 5, background: color, boxShadow: `0 0 6px ${color}` }} />
                        <span style={{ fontFamily: LL.sans, fontSize: 11.5, color: LL.ink2 }}>{name}</span>
                    </div>
                ))}
            </div>
        </div>
    );
}

/** Bottom: the two-handle year slider with a year tag over each handle. */
function Timeline({ lo = 1984, hi = 2023, from = 1984, to = 2023 }: { lo?: number; hi?: number; from?: number; to?: number }) {
    const f = (y: number) => (y - from) / (to - from);
    const Tag = ({ y }: { y: number }) => (
        <span style={{ position: 'absolute', left: `${f(y) * 100}%`, top: -27, transform: 'translateX(-50%)', fontFamily: LL.mono, fontSize: 10, padding: '2px 5px', borderRadius: 2, border: `1px solid ${LL.line}`, background: LL.glass, color: LL.ink, letterSpacing: '0.06em', transition: 'left .1s linear' }}>{Math.round(y)}</span>
    );
    const handle = (y: number): CSSProperties => ({ position: 'absolute', left: `${f(y) * 100}%`, top: -5, width: 14, height: 14, borderRadius: 7, background: LL.ink, transform: 'translateX(-50%)', transition: 'left .1s linear' });
    return (
        <div style={{ position: 'absolute', left: 14, right: 14, bottom: 16, display: 'flex', alignItems: 'center', gap: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontFamily: LL.sans, fontSize: 12, color: LL.ink2 }}>Year {Ico.chevron}</div>
            <div style={{ flex: 1, position: 'relative', height: 4, borderRadius: 2, background: LL.fieldTrack }}>
                <div style={{ position: 'absolute', left: `${f(lo) * 100}%`, width: `${(f(hi) - f(lo)) * 100}%`, top: 0, bottom: 0, background: LL.fieldFill, borderRadius: 2, transition: 'left .1s linear, width .1s linear' }} />
                <Tag y={lo} />
                <Tag y={hi} />
                <div style={handle(lo)} />
                <div style={handle(hi)} />
            </div>
            <div style={{ display: 'flex', gap: 8, color: LL.mute, alignItems: 'center' }}>
                <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.4"><path d="M4 3l6 4-6 4z" /></svg>
                <span style={{ display: 'flex' }}>{Ico.gear}</span>
            </div>
        </div>
    );
}

/* --- the three investigations ----------------------------------------------- */

const ITEMS = LL_DATASET.items.toLocaleString('en-US');

export function OverlayDemo() {
    const t0 = useRef(typeof performance !== 'undefined' ? performance.now() : 0).current;
    const period = 16000;
    const ph = useLoopPhase(t0, period);
    const { theme } = useLanding();
    const pal = llPalette(theme);
    const st = multiState(ph);
    const hasB = st.b > 0.5;
    const hasC = st.c > 0.5;
    const byDs = st.ds > 0.5;
    const groupRows: Array<[string, string]> = LL_GROUPS.map(([n, ci]) => [n, pal[ci]]);
    const dsRows: Array<[string, string]> = [[LL_DATASET.title, pal[2]] as [string, string]]
        .concat(hasB ? [['Microsoft Research', pal[6]] as [string, string]] : [])
        .concat(hasC ? [['E14 Portfolio', pal[3]] as [string, string]] : []);
    return (
        <DemoFrame caption="MultiDataset · engine view">
            <ToolRail active="layers" />
            <div style={{ flex: 1, position: 'relative' }}>
                <DemoCanvas mode="overlay" t0={t0} period={period} theme={theme} />
                <Datasets
                    sets={[[LL_DATASET.title, ITEMS, true], ['Microsoft Research', '2,140', hasB], ['E14 Portfolio', '412', hasC]]}
                    menu={st.menu}
                    rows={[['USPTO (1976)', '18k', false], ['Pandemic Super Spreaders', '640', false], ['Microsoft Research', '2,140', hasB], ['E14 Portfolio', '412', hasC]]}
                />
                <Chat summary={LL_SUMMARY} />
                <Legend by={byDs ? 'Dataset' : 'Group'} options={['Group', 'Dataset']} rows={byDs ? dsRows : groupRows} />
                <Timeline />
            </div>
        </DemoFrame>
    );
}

export function EvolutionDemo() {
    const t0 = useRef(typeof performance !== 'undefined' ? performance.now() : 0).current;
    const period = 14000;
    const ph = useLoopPhase(t0, period);
    const { theme } = useLanding();
    const pal = llPalette(theme);
    const shared = useRef({ count: LL_DATASET.items }).current;
    const { lo, hi } = evoRange(ph);
    return (
        <DemoFrame caption="LandscapeEvolution · engine view">
            <ToolRail active="select" />
            <div style={{ flex: 1, position: 'relative' }}>
                <DemoCanvas mode="evolution" t0={t0} period={period} theme={theme} shared={shared} />
                <Datasets sets={[[LL_DATASET.title, `${shared.count.toLocaleString('en-US')} / ${ITEMS}`, true]]} />
                <Chat summary={LL_SUMMARY} />
                <Legend by="Group" rows={LL_GROUPS.map(([n, ci]) => [n, pal[ci]])} />
                <Timeline lo={lo} hi={hi} />
            </div>
        </DemoFrame>
    );
}

export function SynthesisDemo() {
    const t0 = useRef(typeof performance !== 'undefined' ? performance.now() : 0).current;
    const period = 20000;
    const ph = useLoopPhase(t0, period);
    const { theme } = useLanding();
    const pal = llPalette(theme);
    const st = synthState(ph);
    const query = LL_QUERY.slice(0, Math.round(st.q * LL_QUERY.length));
    const sel: Selection = st.selB ? LL_SEL_B : LL_SEL_A;
    const genTyped = LL_GEN.text.slice(0, Math.round(st.typing * LL_GEN.text.length));
    const chip = (text: string, ci: number) => (
        <span style={{ fontFamily: LL.sans, fontSize: 10.5, padding: '2px 7px', borderRadius: 3, background: pal[ci], color: '#0a0a0a', whiteSpace: 'nowrap' }}>{text}</span>
    );
    const recipe: Selection[] = [st.selA ? LL_SEL_A : null, st.selB ? LL_SEL_B : null].filter((s): s is Selection => s !== null);
    return (
        <DemoFrame caption="IdeaSynthesis · engine view">
            <ToolRail active="wand" />
            <div style={{ flex: 1, position: 'relative' }}>
                <DemoCanvas mode="synthesis" t0={t0} period={period} theme={theme} />
                <Datasets sets={[[LL_DATASET.title, ITEMS, true]]} />
                <Chat query={query} summarizing={st.summarizing} summary={st.summarized ? LL_SUMMARY_Q : LL_SUMMARY} />
                <div style={{ position: 'absolute', top: 62, left: 14, width: 300, maxHeight: 548, overflow: 'hidden', display: 'flex', flexDirection: 'column', gap: 8, opacity: st.panels ? 1 : 0, transform: `translateX(${st.panels ? 0 : -12}px)`, transition: 'opacity .4s, transform .4s' }}>
                    <Panel title="Selection">
                        <div style={{ height: 44, borderRadius: 3, background: sel.grad }} />
                        <div style={{ fontFamily: LL.sans, fontSize: 12.5, fontWeight: 600, color: LL.ink }}>{sel.title}</div>
                        <div style={{ fontFamily: LL.sans, fontSize: 11, lineHeight: 1.4, color: LL.ink2, height: 31, overflow: 'hidden' }}>{sel.text}</div>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                            <span style={{ fontFamily: LL.sans, fontSize: 11, padding: '4px 8px', borderRadius: 3, border: `1px solid ${LL.lineHi}`, color: LL.ink }}>Add to Recipe +</span>
                            {chip(sel.tag, sel.ci)}
                        </div>
                    </Panel>
                    <Panel title="Synthesis Workbench">
                        <div style={lbl}>Recipe</div>
                        {recipe.map((s) => (
                            <div key={s.title} style={{ display: 'flex', alignItems: 'center', gap: 6, fontFamily: LL.sans, fontSize: 11, color: LL.ink2 }}>
                                Consider the <span style={{ padding: '2px 6px', border: `1px solid ${LL.line}`, borderRadius: 3, color: LL.ink }}>Entirety ▾</span> of {chip(s.title, s.ci)}
                                <span style={{ marginLeft: 'auto', color: LL.mute }}>×</span>
                            </div>
                        ))}
                        {!st.selA && <div style={{ fontFamily: LL.sans, fontSize: 11, color: LL.mute }}>Select at least 2 research project descriptions to start a generation…</div>}
                        {st.selB && (
                            <div style={{ fontFamily: LL.sans, fontSize: 11, padding: '6px 10px', borderRadius: 3, background: st.generating ? LL.panelHi : LL.invertBg, color: st.generating ? LL.ink2 : LL.invertFg, textAlign: 'center' }}>
                                {st.generating ? 'Generating…' : 'Generate Research Project Description Idea'}
                            </div>
                        )}
                        <div style={lbl}>Generation</div>
                        <div style={{ fontFamily: LL.sans, fontSize: 11, lineHeight: 1.45, color: st.gen > 0 ? LL.ink2 : LL.mute, height: 96, overflow: 'hidden' }}>
                            {st.gen > 0 ? (
                                <span><span style={{ fontWeight: 600, color: LL.ink }}>{LL_GEN.title}</span><br />{genTyped}</span>
                            ) : 'Generated research project description ideas will appear here…'}
                        </div>
                    </Panel>
                </div>
                <Legend by="Group" rows={LL_GROUPS.map(([n, ci]) => [n, pal[ci]])} />
                <Timeline />
            </div>
        </DemoFrame>
    );
}

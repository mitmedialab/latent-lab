'use client';

import { useMemo, useRef } from 'react';

import { type ClusterSummary, fmt } from '@/lib/brand/mirror/clusters';
import { useMirrorMapStore } from '@/stores/useMirrorMapStore';
import styles from './MapLabels.module.css';

/**
 * Algorithmic Mirror cluster names on the map (mirror-design/mirror-map.html
 * `labels()`): black pills with a hairline, the name in Geist Mono caps and
 * the visible count in mute; the picked cluster is an ink pill. The biggest
 * clusters are named first (more with Settings → Names → All and as the map
 * zooms in), a name never covers another, and names stay clear of the HUD
 * widgets. DOM rather than a deck.gl TextLayer: two colours in one pill, the
 * brand face without an SDF atlas, and a real button to click.
 */

interface ViewLike {
    target?: number[];
    zoom?: number | number[];
}

interface Props {
    clusters: readonly ClusterSummary[];
    viewState: ViewLike;
    width: number;
    height: number;
}

const LETTER = 1.3;

let measureCtx: CanvasRenderingContext2D | null | undefined;
function textWidth(text: string, size: number): number {
    if (measureCtx === undefined) {
        measureCtx = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null;
    }
    if (!measureCtx) return text.length * (size * 0.6 + LETTER);
    measureCtx.font = `500 ${size}px "Geist Mono", ui-monospace, monospace`;
    return measureCtx.measureText(text).width + LETTER * text.length;
}

function rectOf(selector: string): DOMRect | null {
    const el = typeof document !== 'undefined' ? document.querySelector(selector) : null;
    const r = el?.getBoundingClientRect();
    return r && r.width > 0 && r.height > 0 ? r : null;
}

interface Placed {
    key: string;
    name: string;
    count: string;
    x: number;
    y: number;
    w: number;
    selected: boolean;
    match: boolean;
}

export default function MirrorMapLabels({ clusters, viewState, width, height }: Props) {
    const selected = useMirrorMapStore((s) => s.selectedCluster);
    const matchKeys = useMirrorMapStore((s) => s.matchKeys);
    const allNames = useMirrorMapStore((s) => s.allNames);
    const selectCluster = useMirrorMapStore((s) => s.selectCluster);
    const widths = useRef(new Map<string, number>());

    const small = width < 500;
    const fs = small ? 11 : 13;
    const ph = small ? 28 : 32;
    const zoom = Array.isArray(viewState.zoom) ? viewState.zoom[0] : (viewState.zoom ?? 0);
    const [tx, ty] = viewState.target ?? [0, 0];

    const placed = useMemo<Placed[]>(() => {
        if (!width || !height) return [];
        const scale = Math.pow(2, zoom);
        const phone = width <= 700;
        // Keep names inside the free part of the map (mock: LB).
        const tools = rectOf('[data-mirror-tools]');
        const ask = phone ? rectOf('[data-mirror-ask]') : null;
        const bottomEl = rectOf(phone ? '[data-mirror-keys]' : '[data-mirror-time]');
        const panel = phone ? null : rectOf('[data-mirror-panel]');
        const top = Math.max(76, tools?.bottom ?? 0, ask?.bottom ?? 0) + 20;
        const bot = (bottomEl?.top ?? height) - 20;
        const left = phone ? 10 : (panel?.right ?? 0) + 10;

        const base = allNames ? (small ? 14 : 30) : small ? 4 : 8;
        const n = Math.round(base * Math.min(4, Math.sqrt(Math.max(1, scale))));
        const focus = !!selected || matchKeys.size > 0;
        const forced: ClusterSummary[] = [];
        const byKey = new Map(clusters.map((c) => [c.key, c]));
        if (selected && byKey.has(selected)) forced.push(byKey.get(selected)!);
        matchKeys.forEach((k) => {
            const c = byKey.get(k);
            if (c && forced.length < 10 && !forced.includes(c)) forced.push(c);
        });
        const order = [...forced, ...clusters.filter((c) => !forced.includes(c)).slice(0, n)];

        const out: Placed[] = [];
        for (const c of order) {
            const isSel = c.key === selected;
            const isM = matchKeys.has(c.key);
            if (focus && !isSel && !isM) continue;
            let X = (c.x - tx) * scale + width / 2;
            let Y = (c.y - ty) * scale + height / 2;
            if (X < -40 || X > width + 40 || Y < top - 20 || Y > bot + 20) continue;
            const name = c.name.toUpperCase();
            const count = fmt(c.count);
            const wk = `${fs}|${name}|${count}`;
            let w = widths.current.get(wk);
            if (w === undefined) {
                w = textWidth(name, fs) + textWidth(count, fs) + (small ? 32 : 40);
                widths.current.set(wk, w);
            }
            X = Math.max(left, Math.min(width - w - 10, X - w / 2));
            Y = Math.max(top, Math.min(bot, Y));
            if (
                !isSel &&
                out.some((b) => X < b.x + b.w + 6 && X + w + 6 > b.x && Math.abs(Y - b.y) < ph + 4)
            ) {
                continue;
            }
            out.push({ key: c.key, name, count, x: X, y: Y, w, selected: isSel, match: isM });
        }
        return out;
    }, [clusters, zoom, tx, ty, width, height, allNames, selected, matchKeys, small, fs, ph]);

    return (
        <div className={styles.layer} data-mirror-labels aria-label="Cluster names">
            {placed.map((p) => (
                <button
                    key={p.key}
                    type="button"
                    className={`${styles.pill} ${p.selected ? styles.sel : ''} ${p.match ? styles.match : ''}`}
                    style={{ left: p.x, top: p.y - ph / 2, width: p.w, height: ph }}
                    onClick={() => selectCluster(p.key)}
                    aria-pressed={p.selected}
                >
                    <span className={styles.name}>{p.name}</span>
                    <span className={styles.count}>{p.count}</span>
                </button>
            ))}
        </div>
    );
}

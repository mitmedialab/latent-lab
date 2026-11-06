'use client';

import Link from 'next/link';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import {
    PLATFORM_NAMES,
    WEEKDAYS,
    capFirst,
    dayLabel,
    fmt,
    matchClusters,
    monthLabel,
    nearbyClusters,
    platformIndex,
    sharePct,
    clusterKeyOf,
    type ClusterSummary,
} from '@/lib/brand/mirror/clusters';
import { PLATFORM_GROUP_COLORS } from '@/lib/brand/mirror/cloud';
import { stripBrandPrefix } from '@/lib/brand/mirror/format';
import { useMirrorMapStore, type MirrorEnginePanel, type MirrorPoint } from '@/stores/useMirrorMapStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { getWindowStarts, type TimelineWindow } from '@/utils/timeline';
import Dataset from '@/types/Dataset';
import styles from './MapHud.module.css';

const displayDatasetName = (name: string) => stripBrandPrefix(name, 'Algorithmic Mirror');

/**
 * Algorithmic Mirror map HUD (ADR-074), after mirror-design/mirror-map.html:
 * the wordmark, zoom / fit / settings buttons, Ask, the cluster panel, the
 * platform keys and the timeline, floating as glass widgets over the map.
 * Everything is wired to the engine's stores: the keys are the legend's
 * hidden groups, the timeline is the timeline store (range, window, autoplay),
 * Ask hands the question to the engine's chat, and the counts come from the
 * points the map itself publishes (useMirrorMapStore.publish). The engine's
 * own tool rail portals into the settings popover, so no tool is lost.
 */

const PLATFORM_COLORS = PLATFORM_NAMES.map((n) => PLATFORM_GROUP_COLORS[n]);
const MONO_SPLIT = ['#F2F2F2', '#9A9A9A', '#5A5A5A'];
const MONTH_MS = 2629800000;
const WINDOWS: { value: TimelineWindow; label: string }[] = [
    { value: 'free', label: 'Free' },
    { value: 'week', label: 'Week' },
    { value: 'month', label: 'Month' },
    { value: 'year', label: 'Year' },
];
const ENGINE_PANELS: { value: MirrorEnginePanel; label: string }[] = [
    { value: 'legend', label: 'Legend' },
    { value: 'timeline', label: 'Timeline field' },
    { value: 'summary', label: 'Summary map' },
    { value: 'search', label: 'Search' },
    { value: 'topbar', label: 'Dataset bar' },
];
const SUGGESTION = 'What do I watch most?';

/* ---------- icons (the mock's) ---------- */
const IconMinus = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
        <path d="M2 7h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
);
const IconPlus = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
        <path d="M2 7h10M7 2v10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
);
const IconFit = () => (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
        <path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" />
    </svg>
);
const IconSettings = () => (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
        <path d="M2 4h12M2 12h12" />
        <circle cx="5.5" cy="4" r="1.8" fill="var(--knob, #000)" />
        <circle cx="10.5" cy="12" r="1.8" fill="var(--knob, #000)" />
    </svg>
);
const IconClose = () => (
    <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
        <path d="M1 1l8 8M9 1l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
);
const IconPlay = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
        <path d="M3 1.5v11l9.5-5.5z" fill="currentColor" />
    </svg>
);
const IconPause = () => (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
        <path d="M3.5 2v10M10.5 2v10" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
);

function SplitBar({ mix, mono, thin }: { mix: readonly number[]; mono: boolean; thin?: boolean }) {
    return (
        <div className={`${styles.split} ${thin ? styles.splitThin : ''}`} aria-hidden="true">
            {mix.map((v, p) =>
                v ? <i key={p} style={{ flex: v, background: mono ? MONO_SPLIT[p] : PLATFORM_COLORS[p] }} /> : null
            )}
        </div>
    );
}

interface Props {
    dataset: Dataset;
}

export default function MirrorMapHud({ dataset }: Props) {
    /* ---------- stores ---------- */
    const points = useMirrorMapStore((s) => s.points);
    const overview = useMirrorMapStore((s) => s.overview);
    const selected = useMirrorMapStore((s) => s.selectedCluster);
    const selectCluster = useMirrorMapStore((s) => s.selectCluster);
    const setMatchKeys = useMirrorMapStore((s) => s.setMatchKeys);
    const matchKeys = useMirrorMapStore((s) => s.matchKeys);
    const allNames = useMirrorMapStore((s) => s.allNames);
    const setAllNames = useMirrorMapStore((s) => s.setAllNames);
    const mono = useMirrorMapStore((s) => s.mono);
    const setMono = useMirrorMapStore((s) => s.setMono);
    const command = useMirrorMapStore((s) => s.command);
    const zoomFactor = useMirrorMapStore((s) => s.zoomFactor);
    const setToolsHost = useMirrorMapStore((s) => s.setToolsHost);
    const enginePanels = useMirrorMapStore((s) => s.enginePanels);
    const toggleEnginePanel = useMirrorMapStore((s) => s.toggleEnginePanel);

    const selectedGroups = useVisualizationSelectionStore((s) => s.selectedGroups);
    const toggleSelectedGroup = useVisualizationSelectionStore((s) => s.toggleSelectedGroup);
    const colorByField = useVisualizationConfigStore((s) => s.colorByField);

    const timelineRange = useTimelineStore((s) => s.timelineRange);
    const minMax = useTimelineStore((s) => s.minMaxYears);
    const timelineMode = useTimelineStore((s) => s.timelineMode);
    const windowSize = useTimelineStore((s) => s.windowSize);
    const autoplay = useTimelineStore((s) => s.autoplayTriggered);
    const utc = useTimelineStore((s) => s.timelineFieldData != null);

    // Reset the HUD's own state when the map (dataset) goes away.
    useEffect(() => () => useMirrorMapStore.getState().reset(), [dataset.id]);

    /* ---------- derived ---------- */
    const byPlatform = colorByField === 'group';
    const isHidden = useCallback(
        (group: string) => byPlatform && selectedGroups.has(group),
        [byPlatform, selectedGroups]
    );
    const isDate = timelineMode === 'date';
    const inRange = useCallback(
        (p: MirrorPoint) =>
            !timelineRange || (p.date >= timelineRange.min && p.date <= timelineRange.max),
        [timelineRange]
    );
    const fullRange =
        !timelineRange || !minMax || (timelineRange.min <= minMax.min && timelineRange.max >= minMax.max);
    const allOn = PLATFORM_NAMES.every((n) => !isHidden(n));
    const full = fullRange && allOn;
    const shown = overview?.shown ?? 0;
    const clusters = overview?.clusters ?? [];

    const mixOf = useCallback(
        (keys: ReadonlySet<string>) => {
            const mix: [number, number, number] = [0, 0, 0];
            const days = new Array(7).fill(0);
            let lo = Infinity;
            let hi = -Infinity;
            let n = 0;
            for (const p of points) {
                const k = clusterKeyOf(p);
                if (!k || !keys.has(k) || !inRange(p) || isHidden(p.group)) continue;
                n++;
                const pi = platformIndex(p.group);
                if (pi >= 0) mix[pi]++;
                const t = p.rawDate ?? (isDate ? p.date : NaN);
                if (Number.isFinite(t)) {
                    if (t < lo) lo = t;
                    if (t > hi) hi = t;
                    days[new Date(t).getDay()]++;
                }
            }
            const busiest = days.some((d) => d > 0) ? WEEKDAYS[days.indexOf(Math.max(...days))] : null;
            return { n, mix, lo, hi, busiest };
        },
        [points, inRange, isHidden, isDate]
    );

    const detail = useMemo(() => {
        if (!selected || !overview) return null;
        const c = overview.byKey.get(selected);
        if (!c) return null;
        const s = mixOf(new Set([selected]));
        const rank = clusters.findIndex((o) => o.key === selected) + 1;
        return { c, s, rank, near: nearbyClusters(overview, selected, 5) };
    }, [selected, overview, clusters, mixOf]);

    /* ---------- settings popover ---------- */
    const [popOpen, setPopOpen] = useState(false);
    const popRef = useRef<HTMLDivElement>(null);
    const setBtnRef = useRef<HTMLButtonElement>(null);
    useEffect(() => {
        if (!popOpen) return;
        const onDown = (e: PointerEvent) => {
            const t = e.target as Node;
            if (popRef.current?.contains(t) || setBtnRef.current?.contains(t)) return;
            // MUI tooltips of the portalled rail live outside the popover.
            if ((t as HTMLElement).closest?.('[role="tooltip"]')) return;
            setPopOpen(false);
        };
        document.addEventListener('pointerdown', onDown);
        return () => document.removeEventListener('pointerdown', onDown);
    }, [popOpen]);
    const toolsSlot = useCallback((el: HTMLDivElement | null) => setToolsHost(el), [setToolsHost]);

    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.key !== 'Escape') return;
            if (popOpen) setPopOpen(false);
            else if (useMirrorMapStore.getState().selectedCluster) selectCluster(null);
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [popOpen, selectCluster]);

    /* ---------- ask ---------- */
    const [query, setQuery] = useState('');
    const [answer, setAnswer] = useState<{ text: string; keys: string[] } | null>(null);
    const allKeys = useMemo(() => (overview ? Array.from(overview.byKey.keys()) : []), [overview]);
    const runMatch = useCallback(
        (q: string) => {
            setMatchKeys(q.trim() ? matchClusters(q, allKeys) : new Set());
            if (!q.trim()) setAnswer(null);
        },
        [allKeys, setMatchKeys]
    );
    const chips = useMemo(
        () => [SUGGESTION, ...clusters.slice(0, 3).map((c) => capFirst(c.name))],
        [clusters]
    );
    const submit = (q: string) => {
        const text = q.trim();
        if (!text || !overview) return;
        const m = matchClusters(text, allKeys);
        const hits = clusters.filter((c) => m.has(c.key));
        let line: string;
        let keys: string[];
        if (hits.length) {
            const s = mixOf(new Set(hits.map((c) => c.key)));
            const lead = s.mix.indexOf(Math.max(...s.mix));
            const when = Number.isFinite(s.lo) ? `, from ${monthLabel(s.lo)} to ${monthLabel(s.hi)}` : '';
            line = `${fmt(s.n)} videos in ${hits.length} cluster${hits.length > 1 ? 's' : ''}, mostly on ${PLATFORM_NAMES[lead]}${when}. The biggest is ${hits[0].name}.`;
            keys = hits.slice(0, 6).map((c) => c.key);
            setMatchKeys(m);
        } else {
            const top = clusters.slice(0, 3);
            const named = /most|top|biggest|favou?rite/i.test(text);
            const list = top.map((c) => c.name).join(', ').replace(/, ([^,]*)$/, ' and $1');
            line = `${named ? '' : `Nothing in your mirror matches “${text}”. `}Your biggest clusters${full ? '' : ' here'} are ${list}.`;
            keys = top.map((c) => c.key);
            setMatchKeys(new Set(keys));
        }
        setAnswer({ text: line, keys });
        // The engine's chat answers the question in full, with citations.
        const ui = useUIPanelStore.getState();
        ui.setSettingsSelected(false);
        ui.setWorkbenchOpen(false);
        ui.setComparativeDatasetPanelOpen(false);
        ui.setMetadataFiltersPanelOpen(false);
        ui.setProjectionTransformPanelOpen(false);
        ui.setQaSelected(true);
        useSearchQAStore.getState().setPendingQuestion(text);
    };

    /* ---------- platforms ---------- */
    const togglePlatform = (name: string) => {
        if (!byPlatform) return;
        const on = PLATFORM_NAMES.filter((n) => !isHidden(n));
        if (!isHidden(name) && on.length === 1) return; // never all off
        toggleSelectedGroup(name);
    };

    /* ---------- timeline ---------- */
    const fixed = isDate && windowSize !== 'free';
    const months = useMemo(
        () => (isDate && minMax ? getWindowStarts(minMax, 'month', utc) : []),
        [isDate, minMax, utc]
    );
    const windows = useMemo(
        () => (fixed && minMax ? getWindowStarts(minMax, windowSize as Exclude<TimelineWindow, 'free'>, utc) : []),
        [fixed, minMax, windowSize, utc]
    );
    const indexOf = (starts: number[], t: number) => {
        let i = 0;
        for (let k = 0; k < starts.length; k++) if (starts[k] <= t) i = k;
        return i;
    };
    const STEPS = 400; // numeric / id timelines: a plain slider
    const span = fixed ? Math.max(1, windows.length - 1) : isDate ? Math.max(1, months.length - 1) : STEPS;
    const ra = !timelineRange || !minMax
        ? 0
        : fixed
          ? indexOf(windows, timelineRange.min)
          : isDate
            ? indexOf(months, timelineRange.min)
            : Math.round(((timelineRange.min - minMax.min) / Math.max(1, minMax.max - minMax.min)) * STEPS);
    const rb = !timelineRange || !minMax
        ? span
        : fixed
          ? ra
          : isDate
            ? indexOf(months, timelineRange.max)
            : Math.round(((timelineRange.max - minMax.min) / Math.max(1, minMax.max - minMax.min)) * STEPS);

    const stopPlay = () => {
        if (useTimelineStore.getState().autoplayTriggered) useTimelineStore.getState().stopAutoplay();
    };
    const setFrom = (v: number) => {
        if (!minMax) return;
        stopPlay();
        const ts = useTimelineStore.getState();
        if (fixed) {
            ts.setWindowAt(windows[v] ?? minMax.min);
            return;
        }
        const cur = ts.timelineRange ?? minMax;
        const a = Math.min(v, rb);
        const min = isDate
            ? a === 0 ? minMax.min : months[a]
            : minMax.min + (a / STEPS) * (minMax.max - minMax.min);
        ts.setTimelineRange({ min, max: cur.max });
    };
    const setTo = (v: number) => {
        if (!minMax) return;
        stopPlay();
        const ts = useTimelineStore.getState();
        const cur = ts.timelineRange ?? minMax;
        const b = Math.max(v, ra);
        const max = isDate
            ? b >= months.length - 1 ? minMax.max : months[b + 1] - 1
            : minMax.min + (b / STEPS) * (minMax.max - minMax.min);
        ts.setTimelineRange({ min: cur.min, max });
    };
    const setWidth = (w: TimelineWindow) => {
        stopPlay();
        useTimelineStore.getState().setWindowSize(w);
    };
    const togglePlay = () => {
        const ts = useTimelineStore.getState();
        if (!minMax) return;
        if (ts.autoplayTriggered) {
            ts.stopAutoplay();
            return;
        }
        if (fixed) {
            // Play through the windows that hold something.
            const counts = new Array(windows.length).fill(0);
            for (const p of points) if (!isHidden(p.group)) counts[indexOf(windows, p.date)]++;
            const playable = windows.filter((_, i) => counts[i] > 0);
            const ms = windowSize === 'week' ? 450 : windowSize === 'month' ? 650 : 1000;
            ts.startAutoplay(ms, 0, minMax, playable);
            return;
        }
        const cur = ts.timelineRange ?? minMax;
        const step = isDate ? MONTH_MS : ts.timelineAutoplayStep;
        // From the end, play again from the start of the range.
        if (cur.max >= minMax.max) ts.setTimelineRange({ min: cur.min, max: Math.min(minMax.max, cur.min + step) });
        ts.startAutoplay(isDate ? 220 : 120, step, minMax);
    };

    const whenText = (() => {
        if (!timelineRange) return null;
        if (!isDate) return [String(Math.round(timelineRange.min)), String(Math.round(timelineRange.max))];
        const lab = windowSize === 'week' || windowSize === 'month' ? dayLabel : monthLabel;
        return [lab(timelineRange.min, utc).toUpperCase(), lab(timelineRange.max, utc).toUpperCase()];
    })();

    /* ---------- histogram ---------- */
    const histRef = useRef<HTMLCanvasElement>(null);
    const [histW, setHistW] = useState(0);
    useLayoutEffect(() => {
        const el = histRef.current;
        if (!el || typeof ResizeObserver === 'undefined') return;
        const ro = new ResizeObserver(() => setHistW(el.getBoundingClientRect().width));
        ro.observe(el);
        setHistW(el.getBoundingClientRect().width);
        return () => ro.disconnect();
    }, []);
    const perBin = useMemo(() => {
        const n = isDate ? months.length : 100;
        const per = new Array(Math.max(1, n)).fill(0);
        if (!minMax || !points.length) return per;
        for (const p of points) {
            if (isHidden(p.group)) continue;
            const t = p.date;
            if (!Number.isFinite(t) || t < minMax.min || t > minMax.max) continue;
            const i = isDate
                ? indexOf(months, t)
                : Math.min(n - 1, Math.floor(((t - minMax.min) / Math.max(1, minMax.max - minMax.min)) * n));
            per[i]++;
        }
        return per;
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [points, isHidden, months, isDate, minMax]);
    useEffect(() => {
        const cv = histRef.current;
        if (!cv || !histW) return;
        const h = cv.getBoundingClientRect().height;
        const d = Math.min(2, window.devicePixelRatio || 1);
        cv.width = histW * d;
        cv.height = h * d;
        const g = cv.getContext('2d');
        if (!g) return;
        g.setTransform(d, 0, 0, d, 0, 0);
        g.clearRect(0, 0, histW, h);
        const N = perBin.length;
        const cols = Math.min(N, Math.max(2, Math.floor((histW - 24) / 6)));
        const k = N / cols;
        const col = new Array(cols).fill(0);
        for (let i = 0; i < N; i++) col[Math.min(cols - 1, Math.floor(i / k))] += perBin[i];
        const gap = (histW - 24) / (cols - 1);
        const mx = Math.sqrt(Math.max(...col, 1));
        const rows = Math.max(3, Math.floor((h - 6) / 9));
        // In-range test on the bin index scale of the histogram.
        const binOf = (t: number) =>
            isDate ? indexOf(months, t) : minMax ? Math.floor(((t - minMax.min) / Math.max(1, minMax.max - minMax.min)) * N) : 0;
        const lo = timelineRange ? binOf(timelineRange.min) : 0;
        const hi = timelineRange ? binOf(timelineRange.max) : N - 1;
        for (let i = 0; i < cols; i++) {
            const x = 12 + gap * i;
            const hgt = Math.round((Math.sqrt(col[i]) / mx) * rows);
            const a = Math.floor(i * k);
            const b = Math.ceil((i + 1) * k) - 1;
            const inr = b >= lo && a <= hi;
            for (let j = 0; j < rows; j++) {
                const y = h - 5 - j * 9;
                const f = j < hgt;
                g.fillStyle = f ? (inr ? '#D9D9D9' : '#4A4A4A') : '#222';
                g.beginPath();
                g.arc(x, y, f ? Math.min(2, gap * 0.34) : 1, 0, 6.283);
                g.fill();
            }
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [perBin, histW, timelineRange, months, isDate, minMax]);

    /* ---------- dataset details (popover) ---------- */
    const details = useMemo(() => {
        const present = PLATFORM_NAMES.filter((n) => points.some((p) => p.group === n));
        return {
            videos: points.length,
            clusters: overview?.byKey.size ?? 0,
            history: isDate && minMax ? `${monthLabel(minMax.min, utc)} → ${monthLabel(minMax.max, utc)}` : null,
            platforms: present.join(', ') || '—',
        };
    }, [points, overview, isDate, minMax, utc]);

    const fill = fixed
        ? { left: `calc(${(ra / span) * 100}% - ${(ra / span) * 44}px)`, width: '44px' }
        : {
              left: `calc(12px + (100% - 24px) * ${ra / span})`,
              width: `calc((100% - 24px) * ${(rb - ra) / span})`,
          };

    /* ---------- render ---------- */
    return (
        <>
            <div className={styles.ground} aria-hidden="true" />
            <header className={styles.hdr}>
                <Link className={styles.brand} href="/app">
                    Algorithmic Mirror
                </Link>
                <span className={styles.sr}>{displayDatasetName(dataset.name)}</span>
            </header>

            <main className={styles.hud} data-mirror-hud>
                <div className={styles.tools} data-mirror-tools>
                    <button className={styles.ib} type="button" aria-label="Zoom out" onClick={() => command({ kind: 'out' })}>
                        <IconMinus />
                    </button>
                    <button className={styles.ib} type="button" aria-label="Zoom in" onClick={() => command({ kind: 'in' })}>
                        <IconPlus />
                    </button>
                    <button className={styles.ib} type="button" aria-label="Show the whole mirror" onClick={() => command({ kind: 'fit' })}>
                        <IconFit />
                    </button>
                    <button
                        ref={setBtnRef}
                        className={styles.ib}
                        type="button"
                        aria-label="Settings"
                        aria-expanded={popOpen}
                        aria-controls="mirror-settings"
                        onClick={() => setPopOpen((o) => !o)}
                    >
                        <IconSettings />
                    </button>
                    <span className={styles.zoomtag} aria-hidden="true">
                        {zoomFactor > 1.05 ? `${zoomFactor.toFixed(1)}×` : ''}
                    </span>
                    {popOpen && (
                        <div className={styles.pop} id="mirror-settings" ref={popRef} role="dialog" aria-label="Settings">
                            <div className={styles.row}>
                                <span>Names</span>
                                <div className={styles.seg} role="group" aria-label="Names">
                                    <button type="button" aria-pressed={!allNames} onClick={() => setAllNames(false)}>Top</button>
                                    <button type="button" aria-pressed={allNames} onClick={() => setAllNames(true)}>All</button>
                                </div>
                            </div>
                            <div className={styles.row}>
                                <span>Color</span>
                                <div className={styles.seg} role="group" aria-label="Color">
                                    <button type="button" aria-pressed={!mono} onClick={() => setMono(false)}>Platform</button>
                                    <button type="button" aria-pressed={mono} onClick={() => setMono(true)}>Mono</button>
                                </div>
                            </div>
                            <hr />
                            <dl className={styles.dl}>
                                <dt>Mirror</dt>
                                <dd>{displayDatasetName(dataset.name)}</dd>
                                <dt>Videos</dt>
                                <dd>{fmt(details.videos)}</dd>
                                <dt>Clusters</dt>
                                <dd>{fmt(details.clusters)}</dd>
                                {details.history && (
                                    <>
                                        <dt>History</dt>
                                        <dd>{details.history}</dd>
                                    </>
                                )}
                                <dt>Platforms</dt>
                                <dd>{details.platforms}</dd>
                            </dl>
                            <hr />
                            <span className={styles.cap}>Tools</span>
                            <div className={styles.toolsSlot} ref={toolsSlot} data-mirror-tools-slot />
                            <hr />
                            <span className={styles.cap}>Show engine panels</span>
                            <div className={styles.chips}>
                                {ENGINE_PANELS.map((p) => (
                                    <button
                                        key={p.value}
                                        type="button"
                                        className={styles.chip}
                                        aria-pressed={enginePanels.has(p.value)}
                                        onClick={() => toggleEnginePanel(p.value)}
                                    >
                                        {p.label}
                                    </button>
                                ))}
                            </div>
                        </div>
                    )}
                </div>

                <section className={`${styles.glass} ${styles.ask}`} aria-labelledby="mirror-ask-h" data-mirror-ask>
                    <h2 className={styles.sr} id="mirror-ask-h">
                        Ask your mirror
                    </h2>
                    <form
                        className={styles.askForm}
                        autoComplete="off"
                        onSubmit={(e) => {
                            e.preventDefault();
                            submit(query);
                        }}
                    >
                        <input
                            type="text"
                            value={query}
                            placeholder="Search or ask your mirror"
                            aria-label="Search or ask your mirror"
                            onChange={(e) => {
                                setQuery(e.target.value);
                                runMatch(e.target.value);
                            }}
                        />
                        <button className={`${styles.pill} ${styles.solid}`} type="submit">
                            Ask
                        </button>
                    </form>
                    {!query && (
                        <div className={`${styles.chips} ${styles.sugg}`}>
                            {chips.map((c) => (
                                <button
                                    key={c}
                                    type="button"
                                    className={styles.chip}
                                    onClick={() => {
                                        setQuery(c);
                                        runMatch(c);
                                    }}
                                >
                                    {c}
                                </button>
                            ))}
                        </div>
                    )}
                    {answer && query && (
                        <div className={styles.ans}>
                            <p>{answer.text}</p>
                            <div className={styles.chips}>
                                {answer.keys.map((k) => {
                                    const c = overview?.byKey.get(k);
                                    return c ? (
                                        <button key={k} type="button" className={styles.chip} onClick={() => selectCluster(k)}>
                                            {capFirst(c.name)}
                                            <b>{fmt(c.count)}</b>
                                        </button>
                                    ) : null;
                                })}
                            </div>
                        </div>
                    )}
                </section>

                <section
                    className={`${styles.glass} ${styles.panel} ${detail ? '' : styles.idle}`}
                    aria-live="polite"
                    data-mirror-panel
                >
                    {detail ? (
                        <ClusterDetail
                            c={detail.c}
                            s={detail.s}
                            rank={detail.rank}
                            nClusters={clusters.length}
                            shown={shown}
                            full={full}
                            near={detail.near}
                            mono={mono}
                            onClose={() => selectCluster(null)}
                            onPick={(k) => selectCluster(k)}
                        />
                    ) : (
                        <>
                            <div>
                                <div className={styles.big}>{fmt(shown)}</div>
                                <p className={styles.sub}>videos in {fmt(clusters.length)} clusters</p>
                            </div>
                            {clusters.length === 0 ? (
                                <p className={styles.sub} style={{ margin: 0 }}>
                                    Nothing watched in this window.
                                </p>
                            ) : (
                                <div className={styles.stack}>
                                    <span className={styles.cap}>Biggest clusters</span>
                                    <ul className={styles.top}>
                                        {clusters.slice(0, 6).map((c) => (
                                            <li key={c.key}>
                                                <button type="button" onClick={() => selectCluster(c.key)}>
                                                    <span className={styles.nm}>{capFirst(c.name)}</span>
                                                    <span className={styles.n}>{fmt(c.count)}</span>
                                                    <SplitBar mix={c.mix} mono={mono} thin />
                                                </button>
                                            </li>
                                        ))}
                                    </ul>
                                </div>
                            )}
                        </>
                    )}
                </section>

                <div className={`${styles.glass} ${styles.keys}`} role="group" aria-label="Platforms" data-mirror-keys>
                    {PLATFORM_NAMES.map((n, i) => (
                        <button
                            key={n}
                            type="button"
                            className={styles.key}
                            aria-pressed={!isHidden(n)}
                            aria-disabled={!byPlatform}
                            onClick={() => togglePlatform(n)}
                        >
                            <i style={{ background: mono ? 'var(--am-ink)' : PLATFORM_COLORS[i] }} />
                            {n}
                            <span>{fmt(overview?.platformCounts[i] ?? 0)}</span>
                        </button>
                    ))}
                </div>

                <section className={`${styles.glass} ${styles.time}`} aria-label="Time" data-mirror-time>
                    <button
                        className={styles.play}
                        type="button"
                        aria-label={autoplay ? 'Pause' : 'Play through time'}
                        onClick={togglePlay}
                        disabled={!minMax}
                    >
                        {autoplay ? <IconPause /> : <IconPlay />}
                    </button>
                    <div className={styles.tl}>
                        <canvas className={styles.hist} ref={histRef} aria-hidden="true" />
                        <div className={`${styles.range} ${fixed ? styles.fixed : ''}`}>
                            <div className={styles.tr} />
                            <div className={styles.fl} style={fill} />
                            <input
                                type="range"
                                min={0}
                                max={span}
                                value={ra}
                                aria-label={fixed ? 'Window' : 'From'}
                                aria-valuetext={whenText?.[0]}
                                disabled={!minMax}
                                onChange={(e) => setFrom(+e.target.value)}
                                style={{ zIndex: ra > span * 0.95 ? 3 : 1 }}
                            />
                            {!fixed && (
                                <input
                                    type="range"
                                    min={0}
                                    max={span}
                                    value={rb}
                                    aria-label="To"
                                    aria-valuetext={whenText?.[1]}
                                    disabled={!minMax}
                                    onChange={(e) => setTo(+e.target.value)}
                                />
                            )}
                        </div>
                    </div>
                    <div className={styles.opts}>
                        {isDate && (
                            <div className={styles.seg} role="group" aria-label="Width">
                                {WINDOWS.map((w) => (
                                    <button
                                        key={w.value}
                                        type="button"
                                        aria-pressed={windowSize === w.value}
                                        onClick={() => setWidth(w.value)}
                                    >
                                        {w.label}
                                    </button>
                                ))}
                            </div>
                        )}
                    </div>
                    <b className={styles.when}>
                        {whenText ? (
                            <>
                                {whenText[0]} <em>→</em> {whenText[1]}
                            </>
                        ) : null}
                    </b>
                </section>
            </main>
        </>
    );
}

function ClusterDetail({
    c,
    s,
    rank,
    nClusters,
    shown,
    full,
    near,
    mono,
    onClose,
    onPick,
}: {
    c: ClusterSummary;
    s: { n: number; mix: number[]; lo: number; hi: number; busiest: string | null };
    rank: number;
    nClusters: number;
    shown: number;
    full: boolean;
    near: ClusterSummary[];
    mono: boolean;
    onClose: () => void;
    onPick: (key: string) => void;
}) {
    const head = (
        <div className={styles.ph}>
            <span className={styles.cap}>
                Cluster{rank > 0 ? ` · ${String(rank).padStart(2, '0')} of ${nClusters}` : ''}
            </span>
            <button className={styles.x} type="button" aria-label="Close" onClick={onClose}>
                <IconClose />
            </button>
        </div>
    );
    if (!s.n) {
        return (
            <>
                {head}
                <h3 className={styles.phrase}>{c.name}</h3>
                <p className={styles.sub} style={{ margin: 0 }}>
                    Nothing from this cluster in the current platforms and dates.
                </p>
            </>
        );
    }
    return (
        <>
            {head}
            <h3 className={styles.phrase}>{c.name}</h3>
            <div>
                <div className={styles.big}>{fmt(s.n)}</div>
                <p className={styles.sub}>
                    videos · {sharePct(s.n, shown)}% of {full ? 'everything you’ve watched' : 'what’s shown'}
                </p>
            </div>
            <div className={styles.stack12}>
                <SplitBar mix={s.mix} mono={mono} />
                <div className={styles.mix}>
                    {s.mix.map((v, p) =>
                        v ? (
                            <span key={p}>
                                <i className={styles.dot} style={{ background: PLATFORM_COLORS[p] }} />
                                {PLATFORM_NAMES[p]}
                                <b>{Math.round((v / s.n) * 100)}%</b>
                            </span>
                        ) : null
                    )}
                </div>
            </div>
            {(Number.isFinite(s.lo) || s.busiest) && (
                <dl className={styles.facts}>
                    {Number.isFinite(s.lo) && (
                        <div>
                            <dt>Watched</dt>
                            <dd>
                                {monthLabel(s.lo)} → {monthLabel(s.hi)}
                            </dd>
                        </div>
                    )}
                    {s.busiest && (
                        <div>
                            <dt>Busiest day</dt>
                            <dd>{s.busiest}</dd>
                        </div>
                    )}
                </dl>
            )}
            {near.length > 0 && (
                <div className={styles.stack}>
                    <span className={styles.cap}>Nearby</span>
                    <div className={styles.chips}>
                        {near.map((o) => (
                            <button key={o.key} type="button" className={styles.chip} onClick={() => onPick(o.key)}>
                                {capFirst(o.name)}
                            </button>
                        ))}
                    </div>
                </div>
            )}
        </>
    );
}

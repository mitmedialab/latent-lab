import { useCallback, useEffect, useState } from 'react';
import api from '@/lib/api';
import DataBounds from '@/types/DataBounds';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import Data from '@/types/Data';

/**
 * Progressive point loading for the map.
 *
 * Pages of `/dataset/slug/{slug}/data?sort=stream` are fetched with several
 * requests in flight and APPLIED IN STREAM ORDER, so the topic-first reveal
 * (every cluster fills in at once) and the overview pairing are exactly what
 * a sequential stream would produce — only faster. Page sizes start small
 * for a quick first paint and grow with measured throughput; arriving rows
 * are committed to the store in time-batched appends rather than once per
 * response, so the (O(n)) downstream memos and deck.gl attribute uploads run
 * a few dozen times for a 100k-point dataset instead of a few hundred.
 *
 * Two paging modes, chosen from the bounds payload:
 *   - range: bounds.stream_key === 'topic' and bounds.stream_max is a number.
 *     Pages are keyset ranges `(after, until]` over stream_order — O(page)
 *     server-side at any depth, and plannable ahead of time, which is what
 *     makes concurrency safe (a page's content never depends on the pages
 *     fetched before it).
 *   - offset: everything else (v2 datasets, id-ordered streaming while a
 *     backfill runs, stale servers). The classic limit/offset walk.
 */

// First page: small, so the first real points paint as early as possible.
export const FIRST_CHUNK_SIZE = 200;
export const MIN_CHUNK_SIZE = 200;
// Hard ceiling for any page, whatever the dataset/device.
export const MAX_CHUNK_SIZE = 5000;
export const MAX_CONCURRENCY = 6;
// A main-thread task at or above this is logged with the point count it hit
// at ("[load] main thread blocked …"): Chrome's "Page Unresponsive" dialog
// needs a block of several seconds, and the line tells which commit it was.
const LONG_TASK_LOG_MS = 500;

// Commit cadence: at least one frame apart, stretching to this as the
// loaded count grows (each commit re-runs O(n) work downstream).
export const MIN_COMMIT_INTERVAL_MS = 16;
export const MAX_COMMIT_INTERVAL_MS = 250;

export interface ClientHints {
    hardwareConcurrency?: number;
    deviceMemory?: number;
    effectiveType?: string;
    saveData?: boolean;
}

export interface LoadProfile {
    maxChunk: number;
    concurrency: number;
}

/** navigator.* hints, each guarded — all optional across browsers. */
export function readClientHints(): ClientHints {
    if (typeof navigator === 'undefined') return {};
    const nav = navigator as Navigator & {
        deviceMemory?: number;
        connection?: { effectiveType?: string; saveData?: boolean };
    };
    return {
        hardwareConcurrency: nav.hardwareConcurrency,
        deviceMemory: nav.deviceMemory,
        effectiveType: nav.connection?.effectiveType,
        saveData: nav.connection?.saveData,
    };
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/**
 * Page-size cap and request concurrency for a dataset of `total` points on
 * this client. Bigger datasets get bigger pages (fewer round trips); weak
 * devices and slow links get smaller pages and fewer parallel requests so a
 * single response never stalls the main thread for long.
 */
export function planLoadProfile(total: number, hints: ClientHints = {}): LoadProfile {
    // ~25 pages at the cap for any dataset size, within [500, 5000].
    let maxChunk = clamp(Math.round(total / 25), 500, MAX_CHUNK_SIZE);
    const cores = hints.hardwareConcurrency ?? 4;
    let concurrency = cores >= 8 ? 4 : cores >= 4 ? 3 : 2;

    if (hints.deviceMemory !== undefined && hints.deviceMemory <= 2) {
        maxChunk = Math.min(maxChunk, 1500);
        concurrency = Math.min(concurrency, 2);
    }
    switch (hints.effectiveType) {
        case 'slow-2g':
        case '2g':
            maxChunk = Math.min(maxChunk, 1000);
            concurrency = 1;
            break;
        case '3g':
            maxChunk = Math.min(maxChunk, 2000);
            concurrency = Math.min(concurrency, 2);
            break;
        default:
            break;
    }
    if (hints.saveData) {
        maxChunk = Math.min(maxChunk, 1000);
        concurrency = 1;
    }
    // Never more requests in flight than there are pages to fetch.
    const pages = Math.max(1, Math.ceil(Math.max(total, 1) / FIRST_CHUNK_SIZE));
    concurrency = clamp(Math.min(concurrency, pages), 1, MAX_CONCURRENCY);
    return { maxChunk: Math.max(maxChunk, MIN_CHUNK_SIZE), concurrency };
}

/**
 * Next page size from the last page's wall time: double while responses
 * are quick, hold while they are moderate, halve when they are slow.
 */
// Page-time bands for the chunk-size controller. A page's time is mostly
// round trip on a real deployment (a 200-row page took ~700 ms to a
// remote host while the bytes took ~50 ms of it), so the "grow" band must
// sit well above a typical RTT or the stream never leaves the first chunk
// size: with the old 600 ms band a 109k-row dataset walked 546 pages of
// 200 rows. Growing until a page costs ~1.5 s keeps every page cheap for
// the server and still reaches the cap in a handful of pages.
export const GROW_BELOW_MS = 1500;
export const SHRINK_ABOVE_MS = 3000;

export function nextChunkSize(current: number, lastFetchMs: number, maxChunk: number): number {
    let next = current;
    if (lastFetchMs < GROW_BELOW_MS) next = current * 2;
    else if (lastFetchMs > SHRINK_ABOVE_MS) next = Math.floor(current / 2);
    return clamp(next, MIN_CHUNK_SIZE, maxChunk);
}

/** Minimum gap between store commits once `applied` rows are loaded. */
export function commitIntervalMs(applied: number): number {
    return clamp(applied / 400, MIN_COMMIT_INTERVAL_MS, MAX_COMMIT_INTERVAL_MS);
}

export interface ProgressiveLoadingState {
    loaded: number;
    total: number;
    isComplete: boolean;
    // Set when the stream failed (request error or a non-array response, e.g.
    // a proxy/redirect HTML page served with a 200). The chunks fetch the
    // browser->API path, so failures here are invisible server-side — surface
    // them to the caller instead of hanging the loading state forever.
    error: string | null;
    // Restart the stream from scratch (clears already-appended chunks).
    retry: () => void;
}

interface PageRequest {
    index: number;
    start: number; // offset, or the exclusive lower key bound in range mode
    limit: number;
}

export function useProgressiveLoading(
    slug: string,
    bounds: DataBounds | null,
    enabled: boolean
): ProgressiveLoadingState {
    const [loaded, setLoaded] = useState(0);
    const [isComplete, setIsComplete] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [attempt, setAttempt] = useState(0);

    const appendDataPoints = useVisualizationDataStore((s) => s.appendDataPoints);
    const initializeData = useVisualizationDataStore((s) => s.initializeData);
    const setVisualizationLoaded = useLoadingStateStore((s) => s.setVisualizationLoaded);

    const total = bounds?.total ?? 0;
    const streamKey = bounds?.stream_key ?? 'topic';
    const streamMax =
        streamKey === 'topic' && typeof bounds?.stream_max === 'number' && bounds.stream_max > 0
            ? bounds.stream_max
            : null;

    const retry = useCallback(() => {
        setError(null);
        setLoaded(0);
        setIsComplete(false);
        setAttempt((a) => a + 1);
    }, []);

    useEffect(() => {
        if (!enabled || !bounds || total === 0) return;

        // Per-effect-run abort flag. A shared ref here breaks under React
        // StrictMode's dev double-mount: the remounted effect would reset
        // the ref and un-abort the first mount's still-running loop, so two
        // streams append concurrently. A closure variable scopes the abort
        // to exactly this effect run; the AbortController additionally
        // cancels the in-flight requests themselves.
        let aborted = false;
        const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;

        const rangeMode = streamMax !== null;
        // The cursor space to walk: stream_order keys in range mode, row
        // offsets otherwise.
        const keySpace = rangeMode ? streamMax : total;
        const profile = planLoadProfile(total, readClientHints());
        const path = `/dataset/slug/${slug}/data`;

        // ---- planner state ----
        let cursor = 0;
        let nextIndex = 0;
        let size = FIRST_CHUNK_SIZE;
        let inFlight = 0;
        let endSeen = false; // offset mode: a short page marks the end
        // ---- in-order application ----
        const completed = new Map<number, Data[]>();
        let nextToApply = 0;
        // ---- batched commits ----
        let pending: Data[] = [];
        let applied = 0;
        let lastCommit = 0;
        let commitTimer: ReturnType<typeof setTimeout> | null = null;
        let commits = 0;
        const allPoints: Data[] = [];
        // ---- diagnostics ("[load]" console lines) ----
        const t0 = performance.now();
        let pageCount = 0;
        let slowestMs = 0;
        let firstPaintMs: number | null = null;

        console.info(
            `[load] stream start slug=${slug} total=${total} key=${streamKey} ` +
                `mode=${rangeMode ? `range(max=${streamMax})` : 'offset'} ` +
                `concurrency=${profile.concurrency} maxChunk=${profile.maxChunk}`
        );

        // Main-thread stalls while the stream runs, with the point count
        // they hit at: the one line that says WHERE a "Page Unresponsive"
        // happened. Only tasks ≥ LONG_TASK_LOG_MS are logged (one line
        // each), and the observer is dropped when the stream ends.
        let longTasks: PerformanceObserver | null = null;
        if (typeof PerformanceObserver !== 'undefined') {
            try {
                longTasks = new PerformanceObserver((list) => {
                    for (const entry of list.getEntries()) {
                        if (entry.duration < LONG_TASK_LOG_MS) continue;
                        console.warn(
                            `[load] main thread blocked ${Math.round(entry.duration)}ms ` +
                                `at ${applied} points (${pageCount} pages, ${commits} commits, ` +
                                `elapsed=${Math.round(performance.now() - t0)}ms)`
                        );
                    }
                });
                longTasks.observe({ entryTypes: ['longtask'] });
            } catch {
                longTasks = null;
            }
        }
        const stopLongTasks = () => {
            longTasks?.disconnect();
            longTasks = null;
        };

        // A retry re-streams from the start — drop the chunks the failed
        // run already appended so they don't duplicate.
        if (attempt > 0) {
            initializeData([]);
        }

        const exhausted = () =>
            rangeMode ? cursor >= keySpace : cursor >= total || endSeen;

        const fail = (err: unknown) => {
            if (aborted) return;
            aborted = true;
            controller?.abort();
            if (commitTimer) clearTimeout(commitTimer);
            console.error('[useProgressiveLoading]', err);
            setError((err as any)?.message ?? String(err));
        };

        const commitNow = () => {
            commitTimer = null;
            if (aborted || pending.length === 0) return;
            const batch = pending;
            pending = [];
            appendDataPoints(batch);
            for (let i = 0; i < batch.length; i++) allPoints.push(batch[i]);
            const wasEmpty = applied === 0;
            applied += batch.length;
            commits += 1;
            lastCommit = performance.now();
            setLoaded(applied);
            if (wasEmpty) {
                firstPaintMs = Math.round(performance.now() - t0);
                setVisualizationLoaded(true);
            }
        };

        const scheduleCommit = () => {
            if (pending.length === 0 || commitTimer) return;
            const due = lastCommit + commitIntervalMs(applied) - performance.now();
            commitTimer = setTimeout(commitNow, Math.max(0, due));
        };

        const finish = () => {
            if (commitTimer) clearTimeout(commitTimer);
            commitNow();
            stopLongTasks();
            // An empty stream (reducer missing, every row deleted) still
            // counts as "loaded": the loading modal must not spin forever.
            if (firstPaintMs === null) setVisualizationLoaded(true);
            initializeData(allPoints);
            setIsComplete(true);
            const totalMs = performance.now() - t0;
            console.info(
                `[load] stream complete slug=${slug} points=${applied} pages=${pageCount} ` +
                    `commits=${commits} firstPaint=${firstPaintMs ?? '?'}ms in ${Math.round(totalMs)}ms ` +
                    `(avg ${Math.round(totalMs / Math.max(pageCount, 1))}ms/page, ` +
                    `slowest ${Math.round(slowestMs)}ms, maxChunk=${profile.maxChunk}, ` +
                    `concurrency=${profile.concurrency})`
            );
        };

        const onPage = (req: PageRequest, rows: Data[], fetchMs: number) => {
            inFlight -= 1;
            pageCount += 1;
            slowestMs = Math.max(slowestMs, fetchMs);
            if (pageCount === 1 || pageCount % 10 === 0 || fetchMs > 1000) {
                console.info(
                    `[load] page #${pageCount} start=${req.start} limit=${req.limit} ` +
                        `rows=${rows.length} fetch=${Math.round(fetchMs)}ms ` +
                        `elapsed=${Math.round(performance.now() - t0)}ms`
                );
            }
            size = nextChunkSize(size, fetchMs, profile.maxChunk);
            if (!rangeMode && rows.length < req.limit) endSeen = true;

            completed.set(req.index, rows);
            // Apply every page that is now contiguous with what was applied.
            while (completed.has(nextToApply)) {
                const page = completed.get(nextToApply)!;
                completed.delete(nextToApply);
                nextToApply += 1;
                for (let i = 0; i < page.length; i++) pending.push(page[i]);
            }

            launch();
            const done = exhausted() && inFlight === 0 && completed.size === 0;
            if (done) finish();
            else scheduleCommit();
        };

        const fetchPage = async (req: PageRequest) => {
            const params: Record<string, string | number> = {
                sort: 'stream',
                // Echo the ordering the bounds overview used so streamed
                // pages pair with overview points (see DataBounds.stream_key).
                key: streamKey,
                // Only the columns the map renders.
                fields: 'map',
                limit: req.limit,
            };
            if (rangeMode) {
                params.after = req.start;
                params.until = Math.min(req.start + req.limit, keySpace);
            } else {
                params.offset = req.start;
            }
            const tPage = performance.now();
            let rows: Data[];
            try {
                rows = await api.get<Data[]>(path, {
                    params,
                    signal: controller?.signal,
                });
            } catch (e: any) {
                if (aborted) return;
                throw new Error(
                    `Dataset data request failed (GET ${path}, ` +
                        `${rangeMode ? `after ${req.start}` : `offset ${req.start}`}): ` +
                        `${e?.status ? `HTTP ${e.status} — ` : ''}${e?.message ?? e}`
                );
            }
            if (aborted) return;
            if (!Array.isArray(rows)) {
                const preview =
                    typeof rows === 'string'
                        ? `"${(rows as string).slice(0, 80).replace(/\s+/g, ' ')}…"`
                        : typeof rows;
                throw new Error(
                    `Dataset data did not return a JSON array (GET ${path}); got ${preview}. ` +
                        `The browser->API request likely hit an HTML/redirect page — verify ` +
                        `NEXT_PUBLIC_API_URL and that the proxy routes this path to the app server.`
                );
            }
            onPage(req, rows, performance.now() - tPage);
        };

        function launch() {
            while (!aborted && inFlight < profile.concurrency && !exhausted()) {
                const req: PageRequest = { index: nextIndex, start: cursor, limit: size };
                nextIndex += 1;
                cursor += size;
                inFlight += 1;
                fetchPage(req).catch(fail);
            }
        }

        launch();

        return () => {
            aborted = true;
            controller?.abort();
            if (commitTimer) clearTimeout(commitTimer);
            stopLongTasks();
        };
        // streamMax/streamKey derive from bounds; `total` already keys the
        // run on the bounds payload.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [slug, enabled, total, streamMax, streamKey, attempt]);

    return { loaded, total, isComplete, error, retry };
}

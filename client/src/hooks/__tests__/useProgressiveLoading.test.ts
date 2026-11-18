import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { StrictMode, createElement } from 'react';
import {
    useProgressiveLoading,
    planLoadProfile,
    readClientHints,
    nextChunkSize,
    commitIntervalMs,
    FIRST_CHUNK_SIZE,
    MAX_CHUNK_SIZE,
    MIN_CHUNK_SIZE,
} from '../useProgressiveLoading';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';

// --- mocks ---
vi.mock('@/lib/api', () => ({
    default: {
        get: vi.fn(),
    },
}));

import api from '@/lib/api';
const mockGet = vi.mocked(api.get);

const BOUNDS = {
    x_min: -10, x_max: 10, y_min: -5, y_max: 5,
    centroid_x: 0, centroid_y: 0, total: 5,
};

const makePoints = (ids: number[]) =>
    ids.map((id) => ({
        id,
        object_id: id,
        x: id * 0.5,
        y: id * 0.3,
        title: `pt-${id}`,
        group: 'g',
        dataset_id: 1,
        reducer_id: 1,
        cluster: null,
        cluster_topic: null,
        date: null,
        sisters: null,
        hdbscan_cluster: null,
        kmeans_cluster_topic: null,
        hdbscan_cluster_topic: null,
    }));

type Params = Record<string, string | number>;

/**
 * A fake /data endpoint over a dataset of `n` rows with ids 1..n in stream
 * order (stream_order === id). Serves both paging modes. `gaps` removes
 * stream_order keys so range pages come back short. `delayFor` lets a test
 * resolve pages out of order; `onCall` observes every request.
 */
function fakeServer(
    n: number,
    opts: {
        gaps?: number[];
        delayFor?: (params: Params) => number;
        onCall?: (params: Params) => void;
        strictLimit?: boolean;
    } = {}
) {
    const gaps = new Set(opts.gaps ?? []);
    const calls: Params[] = [];
    let inFlight = 0;
    let maxInFlight = 0;
    mockGet.mockImplementation((_path: string, options?: any) => {
        const params: Params = options?.params ?? {};
        calls.push(params);
        opts.onCall?.(params);
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        const limit = Number(params.limit);
        let ids: number[] = [];
        if (params.after !== undefined) {
            const after = Number(params.after);
            const until = Number(params.until);
            for (let k = after + 1; k <= Math.min(until, n); k++) {
                if (!gaps.has(k)) ids.push(k);
            }
            ids = ids.slice(0, limit);
        } else {
            const offset = Number(params.offset ?? 0);
            for (let k = offset + 1; k <= Math.min(offset + limit, n); k++) ids.push(k);
        }
        const rows = makePoints(ids);
        const delay = opts.delayFor?.(params) ?? 0;
        return new Promise((resolve) => {
            setTimeout(() => {
                inFlight -= 1;
                resolve(rows);
            }, delay);
        });
    });
    return { calls, maxInFlight: () => maxInFlight };
}

const rangeBounds = (n: number) => ({
    ...BOUNDS,
    total: n,
    stream_key: 'topic' as const,
    stream_max: n,
});

const storeIds = () => useVisualizationDataStore.getState().dataPoints.map((p) => p.id);

describe('useProgressiveLoading', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
        useLoadingStateStore.getState().resetAllLoading();
        vi.clearAllMocks();
        vi.spyOn(console, 'info').mockImplementation(() => {});
        vi.spyOn(console, 'error').mockImplementation(() => {});
    });
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('loads all chunks and sets isComplete (offset mode on a stale bounds payload)', async () => {
        // total=5, no stream_max → offset paging; one short page ends it.
        fakeServer(5);

        const { result } = renderHook(() =>
            useProgressiveLoading('test-slug', { ...BOUNDS, total: 5 }, true)
        );

        await waitFor(() => expect(result.current.isComplete).toBe(true));
        expect(result.current.loaded).toBe(5);
        expect(storeIds()).toEqual([1, 2, 3, 4, 5]);
        expect(mockGet).toHaveBeenCalledWith(
            '/dataset/slug/test-slug/data',
            expect.objectContaining({
                params: { sort: 'stream', limit: FIRST_CHUNK_SIZE, offset: 0, key: 'topic', fields: 'map' },
            })
        );
    });

    it('echoes the bounds stream_key to the data endpoint', async () => {
        fakeServer(2);

        renderHook(() =>
            useProgressiveLoading(
                'test-slug',
                { ...BOUNDS, total: 2, stream_key: 'id' },
                true
            )
        );

        await waitFor(() =>
            expect(mockGet).toHaveBeenCalledWith(
                '/dataset/slug/test-slug/data',
                expect.objectContaining({
                    params: { sort: 'stream', limit: FIRST_CHUNK_SIZE, offset: 0, key: 'id', fields: 'map' },
                })
            )
        );
    });

    it('sets visualizationLoaded=true after the first commit', async () => {
        fakeServer(3);

        renderHook(() =>
            useProgressiveLoading('test-slug', { ...BOUNDS, total: 3 }, true)
        );

        await waitFor(() =>
            expect(useLoadingStateStore.getState().visualizationLoaded).toBe(true)
        );
    });

    it('does not fetch when enabled=false', async () => {
        renderHook(() => useProgressiveLoading('test-slug', BOUNDS, false));
        expect(mockGet).not.toHaveBeenCalled();
    });

    it('does nothing when bounds is null', async () => {
        renderHook(() => useProgressiveLoading('test-slug', null, true));
        expect(mockGet).not.toHaveBeenCalled();
    });

    describe('range mode (bounds.stream_max)', () => {
        it('walks keyset ranges (after, until] with fields=map and completes', async () => {
            const n = 1300;
            const { calls } = fakeServer(n);
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 5000 });
            expect(result.current.loaded).toBe(n);
            expect(storeIds()).toEqual(Array.from({ length: n }, (_, i) => i + 1));
            // Every request is a range over stream_order, never an offset.
            for (const p of calls) {
                expect(p.offset).toBeUndefined();
                expect(p.fields).toBe('map');
                expect(p.key).toBe('topic');
                expect(Number(p.until) - Number(p.after)).toBeLessThanOrEqual(Number(p.limit));
            }
            // Ranges tile [0, stream_max] exactly once, in launch order.
            const sorted = [...calls].sort((a, b) => Number(a.after) - Number(b.after));
            expect(Number(sorted[0].after)).toBe(0);
            for (let i = 1; i < sorted.length; i++) {
                expect(Number(sorted[i].after)).toBe(Number(sorted[i - 1].until));
            }
            expect(Number(sorted[sorted.length - 1].until)).toBe(n);
        });

        it('applies pages in stream order even when later pages resolve first', async () => {
            const n = 1000;
            fakeServer(n, {
                // The first page is the slowest; later pages race ahead.
                delayFor: (p) => (Number(p.after) === 0 ? 60 : 5),
            });
            const appended: number[][] = [];
            const origAppend = useVisualizationDataStore.getState().appendDataPoints;
            useVisualizationDataStore.setState({
                appendDataPoints: (pts) => {
                    appended.push(pts.map((p) => p.id));
                    origAppend(pts);
                },
            });
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 5000 });
            const ids = storeIds();
            expect(ids).toEqual(Array.from({ length: n }, (_, i) => i + 1));
            // Nothing was committed before page 0 arrived, and every commit
            // was a contiguous, ascending run.
            let expectedNext = 1;
            for (const batch of appended) {
                expect(batch[0]).toBe(expectedNext);
                expectedNext = batch[batch.length - 1] + 1;
            }
        });

        it('keeps several requests in flight, bounded by the profile', async () => {
            const n = 4000;
            const server = fakeServer(n, { delayFor: () => 10 });
            // The hook plans from this machine's hints (jsdom reports the
            // host's core count), so the bound must come from the same ones.
            const profile = planLoadProfile(n, readClientHints());
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 10000 });
            expect(server.maxInFlight()).toBeGreaterThan(1);
            expect(server.maxInFlight()).toBeLessThanOrEqual(profile.concurrency);
            expect(storeIds()).toHaveLength(n);
        });

        it('grows the page size from FIRST_CHUNK_SIZE as pages come back quickly', async () => {
            const n = 60000; // profile cap 2400 rows/page
            const { calls } = fakeServer(n);
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 10000 });
            const limits = calls.map((p) => Number(p.limit));
            expect(limits[0]).toBe(FIRST_CHUNK_SIZE);
            // Non-decreasing (launch order), capped by the profile, and it
            // actually grew.
            const { maxChunk } = planLoadProfile(n, {});
            for (let i = 1; i < limits.length; i++) {
                expect(limits[i]).toBeGreaterThanOrEqual(limits[i - 1]);
                expect(limits[i]).toBeLessThanOrEqual(maxChunk);
            }
            expect(Math.max(...limits)).toBeGreaterThan(FIRST_CHUNK_SIZE);
            // Far fewer requests than the old fixed 500-row walk (120 here).
            expect(calls.length).toBeLessThan(n / 500 / 3);
        });

        it('tolerates gaps in stream_order (short range pages) and still completes', async () => {
            const n = 900;
            const gaps = [150, 151, 152, 400, 401, 899];
            fakeServer(n, { gaps });
            const { result } = renderHook(() =>
                useProgressiveLoading('s', { ...rangeBounds(n), total: n - gaps.length }, true)
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 5000 });
            const ids = storeIds();
            expect(ids).toHaveLength(n - gaps.length);
            expect(new Set(ids).size).toBe(ids.length);
            expect(result.current.loaded).toBe(n - gaps.length);
        });

        it('loaded reaches total and the first commit lands before the last', async () => {
            const n = 2500;
            // Pages must land further apart than the commit throttle
            // (16 ms at this size) and a render: at 5 ms a busy CI runner
            // delivered every page inside one commit, so `loaded` went
            // 0 -> n with nothing in between and the assertion below failed.
            fakeServer(n, { delayFor: () => 40 });
            const seen: number[] = [];
            const { result } = renderHook(() => {
                const s = useProgressiveLoading('s', rangeBounds(n), true);
                seen.push(s.loaded);
                return s;
            });
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 10000 });
            expect(result.current.loaded).toBe(n);
            const distinct = Array.from(new Set(seen));
            // Progress advanced through intermediate values, monotonically.
            expect(distinct.length).toBeGreaterThan(2);
            for (let i = 1; i < distinct.length; i++) {
                expect(distinct[i]).toBeGreaterThan(distinct[i - 1]);
            }
        });
    });

    describe('failure and retry', () => {
        it('surfaces a request failure with the HTTP status and stops', async () => {
            mockGet.mockImplementation(() => {
                const e: any = new Error('boom');
                e.status = 502;
                return Promise.reject(e);
            });
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(1000), true)
            );
            await waitFor(() => expect(result.current.error).not.toBeNull());
            expect(result.current.error).toMatch(/HTTP 502/);
            expect(result.current.error).toMatch(/GET \/dataset\/slug\/s\/data/);
            expect(result.current.isComplete).toBe(false);
        });

        it('rejects a non-array (HTML) response with an actionable message', async () => {
            mockGet.mockResolvedValue('<!doctype html><html>login</html>' as any);
            const { result } = renderHook(() =>
                useProgressiveLoading('s', { ...BOUNDS, total: 3 }, true)
            );
            await waitFor(() => expect(result.current.error).not.toBeNull());
            expect(result.current.error).toMatch(/did not return a JSON array/);
            expect(result.current.error).toMatch(/NEXT_PUBLIC_API_URL/);
        });

        it('retry restarts from the beginning without duplicating rows', async () => {
            const n = 700;
            let failFrom = 300; // fail the page covering key 300 once
            let failed = false;
            mockGet.mockImplementation((_p: string, options?: any) => {
                const params: Params = options?.params ?? {};
                const after = Number(params.after);
                const until = Number(params.until);
                if (!failed && after < failFrom && failFrom <= until) {
                    failed = true;
                    return Promise.reject(new Error('transient'));
                }
                const ids: number[] = [];
                for (let k = after + 1; k <= Math.min(until, n); k++) ids.push(k);
                return new Promise((r) => setTimeout(() => r(makePoints(ids)), 5));
            });
            const { result } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(result.current.error).not.toBeNull());
            failFrom = -1;
            result.current.retry();
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 5000 });
            const ids = storeIds();
            expect(ids).toEqual(Array.from({ length: n }, (_, i) => i + 1));
            expect(result.current.error).toBeNull();
            expect(result.current.loaded).toBe(n);
        });
    });

    describe('abort semantics', () => {
        it('unmount aborts: no rows are appended afterwards and the signal fires', async () => {
            const n = 2000;
            let signal: AbortSignal | undefined;
            fakeServer(n, {
                delayFor: () => 40,
                onCall: () => {},
            });
            const inner = mockGet.getMockImplementation()!;
            mockGet.mockImplementation((p: string, options?: any) => {
                signal = options?.signal;
                return inner(p, options);
            });
            const { unmount } = renderHook(() =>
                useProgressiveLoading('s', rangeBounds(n), true)
            );
            await waitFor(() => expect(mockGet).toHaveBeenCalled());
            unmount();
            expect(signal?.aborted).toBe(true);
            await new Promise((r) => setTimeout(r, 120));
            expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(0);
        });

        it('survives StrictMode double-mount without duplicate rows', async () => {
            const n = 1500;
            fakeServer(n, { delayFor: () => 5 });
            const { result } = renderHook(
                () => useProgressiveLoading('s', rangeBounds(n), true),
                { wrapper: ({ children }) => createElement(StrictMode, null, children) }
            );
            await waitFor(() => expect(result.current.isComplete).toBe(true), { timeout: 5000 });
            const ids = storeIds();
            expect(ids).toHaveLength(n);
            expect(new Set(ids).size).toBe(n);
        });
    });
});

describe('load profile planning', () => {
    it('scales the page cap with dataset size within [500, MAX_CHUNK_SIZE]', () => {
        expect(planLoadProfile(500, {}).maxChunk).toBe(500);
        expect(planLoadProfile(5000, {}).maxChunk).toBe(500);
        expect(planLoadProfile(25000, {}).maxChunk).toBe(1000);
        expect(planLoadProfile(100000, {}).maxChunk).toBe(4000);
        expect(planLoadProfile(1000000, {}).maxChunk).toBe(MAX_CHUNK_SIZE);
    });

    it('picks concurrency from cores and never exceeds the page count', () => {
        expect(planLoadProfile(100000, { hardwareConcurrency: 16 }).concurrency).toBe(4);
        expect(planLoadProfile(100000, { hardwareConcurrency: 4 }).concurrency).toBe(3);
        expect(planLoadProfile(100000, { hardwareConcurrency: 2 }).concurrency).toBe(2);
        expect(planLoadProfile(100000, {}).concurrency).toBe(3); // unknown → 4 cores
        expect(planLoadProfile(150, { hardwareConcurrency: 16 }).concurrency).toBe(1);
    });

    it('backs off on weak devices and slow or metered links', () => {
        expect(planLoadProfile(100000, { deviceMemory: 2 })).toEqual({ maxChunk: 1500, concurrency: 2 });
        expect(planLoadProfile(100000, { effectiveType: '3g', hardwareConcurrency: 16 })).toEqual({ maxChunk: 2000, concurrency: 2 });
        expect(planLoadProfile(100000, { effectiveType: '2g', hardwareConcurrency: 16 })).toEqual({ maxChunk: 1000, concurrency: 1 });
        expect(planLoadProfile(100000, { effectiveType: 'slow-2g' }).concurrency).toBe(1);
        expect(planLoadProfile(100000, { saveData: true, hardwareConcurrency: 16 })).toEqual({ maxChunk: 1000, concurrency: 1 });
        expect(planLoadProfile(100000, { effectiveType: '4g', hardwareConcurrency: 16 })).toEqual({ maxChunk: 4000, concurrency: 4 });
    });

    it('nextChunkSize doubles on fast pages, holds on moderate, halves on slow, within bounds', () => {
        expect(nextChunkSize(200, 100, 4000)).toBe(400);
        expect(nextChunkSize(3000, 100, 4000)).toBe(4000);
        // A ~700 ms page is mostly round trip on a remote deployment: still grow.
        expect(nextChunkSize(200, 700, 4000)).toBe(400);
        expect(nextChunkSize(1000, 2000, 4000)).toBe(1000);
        expect(nextChunkSize(1000, 3500, 4000)).toBe(500);
        expect(nextChunkSize(300, 3500, 4000)).toBe(MIN_CHUNK_SIZE);
    });

    it('commit interval grows with the loaded count between one frame and 250ms', () => {
        expect(commitIntervalMs(0)).toBe(16);
        expect(commitIntervalMs(20000)).toBe(50);
        expect(commitIntervalMs(100000)).toBe(250);
        expect(commitIntervalMs(10000000)).toBe(250);
    });
});

describe('empty streams', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
        useLoadingStateStore.getState().resetAllLoading();
        vi.clearAllMocks();
        vi.spyOn(console, 'info').mockImplementation(() => {});
    });

    it('a dataset whose first page is empty completes and releases the loading modal', async () => {
        mockGet.mockResolvedValue([]);
        const { result } = renderHook(() =>
            useProgressiveLoading('s', { ...BOUNDS, total: 10 }, true)
        );
        await waitFor(() => expect(result.current.isComplete).toBe(true));
        expect(result.current.loaded).toBe(0);
        expect(useLoadingStateStore.getState().visualizationLoaded).toBe(true);
    });
});

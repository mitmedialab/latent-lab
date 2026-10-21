import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import {
    ATLAS_POLL_DELAYS_MS,
    ATLAS_POLL_MAX_MS,
    EMPTY_ATLAS_STATE,
    atlasPollDelay,
    atlasSignature,
    parseAtlasResponse,
    shouldKeepPolling,
    useAtlas,
} from '../useAtlas';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';

const ATLAS = { url: '/dataset/demo/atlas/atlas_0.png', width: 4096, height: 4096, index: 0 };
const META = { atlas_0: { '1.png': { x: 0, y: 0, width: 0.1, height: 0.1 }, default: { x: 0, y: 0, width: 0.001, height: 0.001 } } };

const ready = { atlases: [ATLAS], metadata: META, pending: false, tiles: 1 };
const building = { atlases: [], metadata: {}, pending: true, tiles: 0 };

type Reply = { ok?: boolean; status?: number; body?: unknown; reject?: Error };

function fetchQueue(replies: Reply[]) {
    const calls: string[] = [];
    const fetchMock = vi.fn(async (url: string) => {
        calls.push(url);
        const reply = replies.length > 1 ? replies.shift()! : replies[0];
        if (reply.reject) throw reply.reject;
        return {
            ok: reply.ok ?? true,
            status: reply.status ?? 200,
            statusText: 'OK',
            json: async () => reply.body,
        } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);
    return { calls, fetchMock };
}

// Flush the fetch → json → setState microtask chain.
const settle = () => act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe('atlas polling helpers', () => {
    it('backs off from 3 s and settles at 30 s', () => {
        expect(atlasPollDelay(0)).toBe(3000);
        expect(atlasPollDelay(1)).toBe(5000);
        expect(atlasPollDelay(ATLAS_POLL_DELAYS_MS.length - 1)).toBe(30000);
        expect(atlasPollDelay(99)).toBe(30000);
        expect(atlasPollDelay(-1)).toBe(3000);
    });

    it('polls only while the server says pending, and not forever', () => {
        expect(shouldKeepPolling(true, 0)).toBe(true);
        expect(shouldKeepPolling(true, ATLAS_POLL_MAX_MS - 1)).toBe(true);
        expect(shouldKeepPolling(true, ATLAS_POLL_MAX_MS)).toBe(false);
        expect(shouldKeepPolling(false, 0)).toBe(false);
        expect(shouldKeepPolling(undefined, 0)).toBe(false);
        expect(shouldKeepPolling('true', 0)).toBe(false);
    });

    it('signs a response by atlas and tile counts', () => {
        expect(atlasSignature(ready)).toBe('1|2');
        expect(atlasSignature(building)).toBe('0|0');
        expect(atlasSignature(null)).toBe('0|0');
        expect(atlasSignature({ atlases: [ATLAS, ATLAS], metadata: { atlas_0: META.atlas_0, atlas_1: { '2.png': {} } } })).toBe('2|3');
    });

    it('parses a response into layer-ready state with busted URLs', () => {
        const state = parseAtlasResponse(ready, '?v=1&t=2');
        expect(state.atlases[0].url).toBe('/dataset/demo/atlas/atlas_0.png?v=1&t=2');
        expect(state.widths).toEqual([4096]);
        expect(state.heights).toEqual([4096]);
        expect(state.metadata).toBe(META);
        expect(state.pending).toBe(false);
        expect(parseAtlasResponse({ atlases: [{ url: '/a', index: 0 }], metadata: {} }, '').widths).toEqual([2048]);
        // Nothing yet: the shared empty state (stable identity) unless pending.
        expect(parseAtlasResponse({ atlases: [], metadata: {} }, '')).toBe(EMPTY_ATLAS_STATE);
        expect(parseAtlasResponse(building, '')).toEqual({ ...EMPTY_ATLAS_STATE, pending: true });
        expect(parseAtlasResponse(undefined, '')).toBe(EMPTY_ATLAS_STATE);
    });
});

describe('useAtlas', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        useLoadingStateStore.setState({ atlasLoading: false });
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    it('fetches once when the atlas is ready and toggles the loading veil around it', async () => {
        const { calls } = fetchQueue([{ body: ready }]);
        const { result } = renderHook(() => useAtlas('demo', 'http://api', 0));
        expect(useLoadingStateStore.getState().atlasLoading).toBe(true);
        await settle();
        expect(calls).toHaveLength(1);
        expect(calls[0]).toMatch(/^http:\/\/api\/dataset\/demo\/atlas\?v=0&t=\d+$/);
        expect(result.current.atlases).toHaveLength(1);
        expect(result.current.atlases[0].url).toMatch(/atlas_0\.png\?v=0&t=\d+$/);
        expect(result.current.metadata).toEqual(META);
        expect(result.current.pending).toBe(false);
        expect(useLoadingStateStore.getState().atlasLoading).toBe(false);
        await advance(120_000);
        expect(calls).toHaveLength(1);
    });

    it('polls with backoff while pending and stops once the atlas lands', async () => {
        const { calls } = fetchQueue([{ body: building }, { body: building }, { body: ready }]);
        const { result } = renderHook(() => useAtlas('demo', 'http://api', 3));
        await settle();
        expect(calls).toHaveLength(1);
        expect(result.current.pending).toBe(true);
        expect(result.current.atlases).toEqual([]);
        // The veil covered the first request only; polls run behind the live map.
        expect(useLoadingStateStore.getState().atlasLoading).toBe(false);
        const afterFirst = result.current;

        await advance(ATLAS_POLL_DELAYS_MS[0] - 1);
        expect(calls).toHaveLength(1);
        await advance(1);
        await settle();
        expect(calls).toHaveLength(2);
        // Same answer (still building): no state churn.
        expect(result.current).toBe(afterFirst);
        expect(useLoadingStateStore.getState().atlasLoading).toBe(false);

        await advance(ATLAS_POLL_DELAYS_MS[1]);
        await settle();
        expect(calls).toHaveLength(3);
        expect(result.current.atlases).toHaveLength(1);
        expect(result.current.pending).toBe(false);
        expect(calls[2]).toMatch(/\?v=3&t=\d+$/);

        await advance(10 * 60 * 1000);
        expect(calls).toHaveLength(3);
    });

    it('gives up after the polling budget', async () => {
        const { calls } = fetchQueue([{ body: building }]);
        renderHook(() => useAtlas('demo', 'http://api', 0));
        await settle();
        let elapsed = 0;
        while (elapsed < ATLAS_POLL_MAX_MS + 60_000) {
            await advance(30_000);
            await settle();
            elapsed += 30_000;
        }
        const n = calls.length;
        expect(n).toBeGreaterThan(5);
        expect(n).toBeLessThan(ATLAS_POLL_MAX_MS / 30_000 + ATLAS_POLL_DELAYS_MS.length + 2);
        await advance(10 * 60 * 1000);
        expect(calls).toHaveLength(n);
    });

    it('cancels a scheduled poll on unmount and on a slug change', async () => {
        const { calls } = fetchQueue([{ body: building }]);
        const { unmount } = renderHook(() => useAtlas('demo', 'http://api', 0));
        await settle();
        expect(calls).toHaveLength(1);
        unmount();
        await advance(60_000);
        expect(calls).toHaveLength(1);

        const { rerender } = renderHook(({ slug }) => useAtlas(slug, 'http://api', 0), {
            initialProps: { slug: 'one' },
        });
        await settle();
        expect(calls).toHaveLength(2);
        rerender({ slug: 'two' });
        await settle();
        expect(calls).toHaveLength(3);
        expect(calls[2]).toContain('/dataset/two/atlas');
        await advance(ATLAS_POLL_DELAYS_MS[0]);
        await settle();
        // Only the live effect polls: one more request, for "two".
        expect(calls).toHaveLength(4);
        expect(calls[3]).toContain('/dataset/two/atlas');
    });

    it('refetches when atlasVersion changes (a reprocess)', async () => {
        const { calls } = fetchQueue([{ body: ready }]);
        const { rerender } = renderHook(({ v }) => useAtlas('demo', 'http://api', v), { initialProps: { v: 0 } });
        await settle();
        rerender({ v: 1 });
        await settle();
        expect(calls).toHaveLength(2);
        expect(calls[1]).toMatch(/\?v=1&t=\d+$/);
    });

    it('clears the atlas on a failed response and does not poll', async () => {
        const { calls } = fetchQueue([{ ok: false, status: 500, body: null }]);
        const { result } = renderHook(() => useAtlas('demo', 'http://api', 0));
        await settle();
        expect(result.current).toBe(EMPTY_ATLAS_STATE);
        expect(useLoadingStateStore.getState().atlasLoading).toBe(false);
        await advance(60_000);
        expect(calls).toHaveLength(1);

        fetchQueue([{ reject: new Error('network down') }]);
        const second = renderHook(() => useAtlas('other', 'http://api', 0));
        await settle();
        expect(second.result.current).toBe(EMPTY_ATLAS_STATE);
    });

    it('does nothing without a slug', async () => {
        const { calls } = fetchQueue([{ body: ready }]);
        const { result } = renderHook(() => useAtlas(undefined, 'http://api', 0));
        await settle();
        expect(calls).toHaveLength(0);
        expect(result.current).toBe(EMPTY_ATLAS_STATE);
        expect(useLoadingStateStore.getState().atlasLoading).toBe(false);
    });
});

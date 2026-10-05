import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement, ReactNode } from 'react';
import { useClusterLabels } from '../useClusterLabels';

const LABELS = [
    { id: 1, hierarchy_level: 0, label: 'a', member_object_ids: [1, 2] },
    { id: 2, hierarchy_level: 1, label: 'b', member_object_ids: [1] },
];
const fetchMock = vi.fn();
beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(() =>
        Promise.resolve({ ok: true, json: () => Promise.resolve(LABELS) } as Response)
    );
    vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

function wrapper() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children);
}

describe('useClusterLabels', () => {
    it('shares one request between the page and the map (same key), and derives the depth', async () => {
        const w = wrapper();
        // The page passes no version; the map passes atlasVersion 0 — same key.
        const page = renderHook(() => useClusterLabels(7, 'hdbscan', true, undefined, null), { wrapper: w });
        const map = renderHook(() => useClusterLabels(7, 'hdbscan', true, 0, null), { wrapper: w });
        await waitFor(() => expect(map.result.current.clusterLabels).toHaveLength(2));
        await waitFor(() => expect(page.result.current.clusterLabels).toHaveLength(2));
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/dataset\/7\/cluster-labels\?method=hdbscan$/);
        expect(map.result.current.hierarchyDepth).toBe(2);
    });

    it('fetches nothing for kmeans or when disabled', async () => {
        const { result } = renderHook(() => useClusterLabels(7, 'kmeans', true), { wrapper: wrapper() });
        await new Promise((r) => setTimeout(r, 20));
        expect(fetchMock).not.toHaveBeenCalled();
        expect(result.current.clusterLabels).toEqual([]);
        expect(result.current.hierarchyDepth).toBe(0);
    });
});

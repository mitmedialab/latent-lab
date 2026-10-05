import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement, ReactNode } from 'react';
import { fetchLapJVForEachTopic, useLapJVOnTopics } from '../useLapJV';
import FormattedData from '../../types/FormattedData';

const point = (id: number, x = id, y = -id): FormattedData =>
    ({ id, object_id: id, dataset_id: 7, x, y, color: Uint8Array.from([1, 2, 3]) }) as any;

function wrapper() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children);
}

const fetchMock = vi.fn();
beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const jsonResponse = (body: unknown) =>
    Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) } as Response);

describe('useLapJVOnTopics', () => {
    it('sends nothing to the server while disabled (any mode but the organized grid, or mid-stream)', async () => {
        fetchMock.mockImplementation(() => jsonResponse([{}, {}]));
        const data = [point(1), point(2)];
        const { result } = renderHook(
            () => useLapJVOnTopics(data, 7, new Set(), {}, false),
            { wrapper: wrapper() }
        );
        await new Promise((r) => setTimeout(r, 20));
        expect(fetchMock).not.toHaveBeenCalled();
        expect(result.current.topicHierarchy).toEqual({});
        expect(result.current.topicsGridData).toEqual([]);
    });

    it('fetches the grid assignment, then one lapjv solve per topic, once enabled', async () => {
        fetchMock.mockImplementation((url: string) => {
            if (String(url).endsWith('/grid-topic-assignment')) {
                return jsonResponse([{ turbines: [1, 2], blades: [3] }, { energy: { turbines: {}, blades: {} } }]);
            }
            if (String(url).endsWith('/lapjv')) return jsonResponse([0, 1]);
            throw new Error(`unexpected ${url}`);
        });
        const data = [point(1), point(2), point(3)];
        const { result } = renderHook(
            () => useLapJVOnTopics(data, 7, new Set(), {}, true),
            { wrapper: wrapper() }
        );
        await waitFor(() => expect(result.current.topicsGridData.length).toBe(2));
        const urls = fetchMock.mock.calls.map((c) => String(c[0]));
        expect(urls.filter((u) => u.endsWith('/grid-topic-assignment'))).toHaveLength(1);
        expect(urls.filter((u) => u.endsWith('/lapjv'))).toHaveLength(2);
        expect(result.current.allTopics.has('turbines')).toBe(true);
    });
});

describe('fetchLapJVForEachTopic', () => {
    it('solves only topics whose members are all loaded; a partial topic gets an empty grid without throwing', async () => {
        fetchMock.mockImplementation((url: string, init: RequestInit) => {
            expect(String(url)).toMatch(/\/lapjv$/);
            const body = JSON.parse(String(init.body));
            return jsonResponse(body.curr_positions.map((_: unknown, i: number) => i));
        });
        const loaded = [point(1), point(2)];
        const out = await fetchLapJVForEachTopic({ complete: [1, 2], partial: [2, 3] }, loaded);
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(out.find((t) => t.topicText === 'complete')?.gridData).toHaveLength(2);
        expect(out.find((t) => t.topicText === 'partial')?.gridData).toEqual([]);
    });
});

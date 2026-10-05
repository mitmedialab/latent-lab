import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement, ReactNode } from 'react';
import { useMetadataFields, useRequireMetadataFields } from '../useMetadataFields';
import {
    resolveRequiredFields,
    useMetadataRequirementsStore,
} from '@/stores/useMetadataRequirementsStore';

vi.mock('@/lib/api', () => ({ default: { get: vi.fn() } }));
import api from '@/lib/api';
const mockGet = vi.mocked(api.get);

const SUMMARY = [
    { name: 'year', is_numeric: true, is_categorical: false, values: [], count: 3, min: 1999, max: 2010, all_integers: true, sample: [1999, 2005, 2010] },
    { name: 'label', is_numeric: false, is_categorical: true, values: [], count: 2, unique_values: ['a', 'b'], sample: ['a', 'b'] },
];
const FULL: Record<string, any> = {
    year: { ...SUMMARY[0], values: [{ object_id: 1, value: 1999 }, { object_id: 2, value: 2005 }, { object_id: 3, value: 2010 }] },
    label: { ...SUMMARY[1], values: [{ object_id: 1, value: 'a' }, { object_id: 2, value: 'b' }] },
};

function serve() {
    const calls: Record<string, any>[] = [];
    mockGet.mockImplementation((_path: string, options?: any) => {
        const params = options?.params ?? {};
        calls.push(params);
        if (params.fields === 'summary') return Promise.resolve(SUMMARY);
        if (params.field) return Promise.resolve(FULL[params.field] ? [FULL[params.field]] : []);
        return Promise.resolve([]);
    });
    return calls;
}

function wrapper() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client }, children);
}

describe('useMetadataFields', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        useMetadataRequirementsStore.getState().reset();
    });

    it('loads the summary only, keeps the full shape, and reports loading until it lands', async () => {
        const calls = serve();
        const { result } = renderHook(() => useMetadataFields('s', []), { wrapper: wrapper() });
        expect(result.current.metadataLoading).toBe(true);
        await waitFor(() => expect(result.current.metadataLoading).toBe(false));
        expect(result.current.metadata.map((f) => f.name)).toEqual(['year', 'label']);
        expect(result.current.metadata[0].values).toEqual([]);
        expect(result.current.metadata[0].count).toBe(3);
        expect(calls).toEqual([{ fields: 'summary' }]);
        expect(result.current.pendingFields).toEqual([]);
    });

    it('fetches values for required fields only, merges them, and drops them when the need clears', async () => {
        const calls = serve();
        const { result, rerender } = renderHook(
            ({ req }: { req: string[] | null }) => {
                useRequireMetadataFields('colorBy', req);
                return useMetadataFields('s', []);
            },
            { wrapper: wrapper(), initialProps: { req: ['label', 'unknown'] as string[] | null } }
        );
        await waitFor(() =>
            expect(result.current.metadata.find((f) => f.name === 'label')?.values).toHaveLength(2)
        );
        // year was never requested; the unknown name was ignored.
        expect(result.current.metadata.find((f) => f.name === 'year')?.values).toEqual([]);
        expect(calls.filter((c) => c.field).map((c) => c.field)).toEqual(['label']);
        rerender({ req: null });
        await waitFor(() =>
            expect(result.current.metadata.find((f) => f.name === 'label')?.values).toEqual([])
        );
    });

    it("'all' loads every field and requirements from different keys compose", async () => {
        serve();
        const { result } = renderHook(
            () => {
                useRequireMetadataFields('listView', 'all');
                useRequireMetadataFields('timeline', ['year']);
                return useMetadataFields('s', []);
            },
            { wrapper: wrapper() }
        );
        await waitFor(() =>
            expect(result.current.metadata.every((f) => f.values.length > 0)).toBe(true)
        );
        expect(resolveRequiredFields(useMetadataRequirementsStore.getState().requirements)).toEqual({
            all: true,
            names: ['year'],
        });
    });

    it('reports fields whose values are still in flight', async () => {
        let release: (v: any) => void = () => {};
        mockGet.mockImplementation((_p: string, options?: any) => {
            const params = options?.params ?? {};
            if (params.fields === 'summary') return Promise.resolve(SUMMARY);
            return new Promise((r) => {
                release = r;
            });
        });
        const { result } = renderHook(
            () => {
                useRequireMetadataFields('colorBy', ['year']);
                return useMetadataFields('s', []);
            },
            { wrapper: wrapper() }
        );
        await waitFor(() => expect(result.current.pendingFields).toEqual(['year']));
        release([FULL.year]);
        await waitFor(() => expect(result.current.pendingFields).toEqual([]));
        expect(result.current.metadata[0].values).toHaveLength(3);
    });

    it('without a slug returns the initial fields and never fetches', () => {
        serve();
        const initial = [{ name: 'x', values: [{ object_id: 1, value: 1 }] }];
        const { result } = renderHook(() => useMetadataFields(undefined, initial), { wrapper: wrapper() });
        expect(result.current.metadata).toBe(initial);
        expect(result.current.metadataLoading).toBe(false);
        expect(mockGet).not.toHaveBeenCalled();
    });
});

describe('useMetadataRequirementsStore', () => {
    it('normalizes, dedupes and ignores no-op updates', () => {
        const store = useMetadataRequirementsStore.getState();
        store.reset();
        store.setRequirement('a', ['b', 'a', 'b', '']);
        const first = useMetadataRequirementsStore.getState().requirements;
        expect(first).toEqual({ a: ['a', 'b'] });
        store.setRequirement('a', ['a', 'b']);
        expect(useMetadataRequirementsStore.getState().requirements).toBe(first);
        store.setRequirement('a', null);
        expect(useMetadataRequirementsStore.getState().requirements).toEqual({});
        store.setRequirement('a', null);
        expect(resolveRequiredFields({})).toEqual({ all: false, names: [] });
    });
});

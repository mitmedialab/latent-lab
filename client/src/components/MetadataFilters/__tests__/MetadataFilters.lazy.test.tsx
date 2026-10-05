import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import MetadataFilters from '../index';
import { useMetadataFiltersStore } from '@/stores/useMetadataFiltersStore';
import { useMetadataRequirementsStore } from '@/stores/useMetadataRequirementsStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';

vi.mock('@/lib/api', () => ({ default: { get: vi.fn() } }));
import api from '@/lib/api';
const mockGet = vi.mocked(api.get);

const SUMMARY = [
    { name: 'score', type: 'FLOAT', is_numeric: true, is_categorical: false, values: [],
      count: 4, min: 1, max: 4, all_integers: true, sample: [1, 2, 3, 4] },
    { name: 'label', type: 'VARCHAR', is_numeric: false, is_categorical: true, values: [],
      count: 4, unique_values: ['a', 'b'], sample: ['a', 'b', 'a', 'b'] },
];
const FULL: Record<string, any> = {
    score: { ...SUMMARY[0], values: [1, 2, 3, 4].map((v, i) => ({ object_id: 100 + i, value: v })) },
    label: { ...SUMMARY[1], values: ['a', 'b', 'a', 'b'].map((v, i) => ({ object_id: 100 + i, value: v })) },
};

const points = [0, 1, 2, 3].map(
    (i) => ({ id: i, object_id: 100 + i, x: i, y: i, dataset_id: 1, title: `p${i}` }) as Data
);
const dataset = { id: 1, slug: 'ds', settings: {} } as unknown as Dataset;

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

function renderPanel() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        createElement(
            QueryClientProvider,
            { client },
            createElement(MetadataFilters, { data: points, dataset })
        )
    );
}

describe('MetadataFilters lazy loading', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        useMetadataRequirementsStore.getState().reset();
        useMetadataFiltersStore.setState({
            filters: new Map(),
            filteredObjectIds: null,
            fieldsRequested: false,
            fieldsLoaded: false,
        });
        useUIPanelStore.setState({ metadataFiltersPanelOpen: true } as any);
    });

    it('lists every field from the summary without fetching a single column', async () => {
        const calls = serve();
        renderPanel();
        await waitFor(() => expect(screen.getByText('score')).toBeInTheDocument());
        expect(screen.getByText('label')).toBeInTheDocument();
        // Counts come from the summary, not from the 4-value sample length.
        expect(screen.getAllByText('4 items').length).toBeGreaterThanOrEqual(2);
        expect(calls).toEqual([{ fields: 'summary' }]);
        const filters = useMetadataFiltersStore.getState().filters;
        const score = filters.get('score');
        expect(score?.type).toBe('numeric');
        if (score?.type === 'numeric') {
            expect(score.dataMin).toBe(1);
            expect(score.dataMax).toBe(4);
        }
        const label = filters.get('label');
        expect(label?.type === 'categorical' && label.allValues).toEqual(['a', 'b']);
    });

    it('loads only the enabled field and applies the filter once its values arrive', async () => {
        const calls = serve();
        renderPanel();
        await waitFor(() => expect(useMetadataFiltersStore.getState().filters.has('score')).toBe(true));
        act(() => {
            useMetadataFiltersStore.getState().updateFilterRange('score', 3, 4);
            useMetadataFiltersStore.getState().toggleFilter('score', true);
        });
        await waitFor(() =>
            expect(useMetadataFiltersStore.getState().filteredObjectIds).toEqual(new Set([102, 103]))
        );
        expect(calls.filter((c) => c.field).map((c) => c.field)).toEqual(['score']);
        // Disabling clears the requirement (nothing else is fetched).
        act(() => useMetadataFiltersStore.getState().toggleFilter('score', false));
        await waitFor(() => expect(useMetadataFiltersStore.getState().filteredObjectIds).toBeNull());
        expect(calls.filter((c) => c.field).map((c) => c.field)).toEqual(['score']);
    });

    it('a categorical filter loads its column and narrows by selection', async () => {
        const calls = serve();
        renderPanel();
        await waitFor(() => expect(useMetadataFiltersStore.getState().filters.has('label')).toBe(true));
        act(() => {
            useMetadataFiltersStore.getState().toggleCategoryValue('label', 'b', false);
            useMetadataFiltersStore.getState().toggleFilter('label', true);
        });
        await waitFor(() =>
            expect(useMetadataFiltersStore.getState().filteredObjectIds).toEqual(new Set([100, 102]))
        );
        expect(calls.filter((c) => c.field).map((c) => c.field)).toEqual(['label']);
    });

    it('the chat agent request loads every field and flips fieldsLoaded', async () => {
        const calls = serve();
        useUIPanelStore.setState({ metadataFiltersPanelOpen: false } as any);
        renderPanel();
        await waitFor(() => expect(calls.length).toBeGreaterThan(0));
        expect(useMetadataFiltersStore.getState().fieldsLoaded).toBe(false);
        act(() => useMetadataFiltersStore.getState().requestFields());
        await waitFor(() => expect(useMetadataFiltersStore.getState().fieldsLoaded).toBe(true));
        expect(new Set(calls.filter((c) => c.field).map((c) => c.field))).toEqual(new Set(['score', 'label']));
    });
});

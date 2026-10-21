import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
    fireEvent,
    render,
    screen,
    waitFor,
    within,
} from '@testing-library/react';
import React from 'react';

import Settings from '@/components/Settings';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import Dataset from '@/types/Dataset';

// --- mocks ---------------------------------------------------------------

const { mockSessionRef } = vi.hoisted(() => ({
    mockSessionRef: {
        current: {
            data: null as null | { user: { id: string } },
            status: 'unauthenticated' as
                | 'authenticated'
                | 'unauthenticated'
                | 'loading',
        },
    },
}));

vi.mock('next-auth/react', () => ({
    useSession: () => mockSessionRef.current,
}));

vi.mock('next/navigation', () => ({
    useSearchParams: () => new URLSearchParams(''),
}));

vi.mock('@/hooks/useDatasetUpdates', () => ({
    useDatasetUpdates: () => ({ rerunUMAP: vi.fn() }),
}));

// --- fixtures ------------------------------------------------------------

const OWNER_ID = '7';

const dataset = {
    id: 42,
    name: 'Papers',
    slug: 'papers',
    owner_id: OWNER_ID,
    data_type: 'csv',
    num_objects: 1200,
    settings: {
        engine: 'v2',
        embedding_model: 'text-embedding-3-small',
        clustering_methods: ['hdbscan'],
        topic_methods: ['top_down'],
        timeline_field: 'year',
    },
} as unknown as Dataset;

const metadata = [
    { name: 'year', is_numeric: true },
    { name: 'region', is_numeric: false },
    { name: 'Cosine: climate', is_numeric: true, _conceptCosine: true },
];

const colorSchemes = { Rainbow: (t: number) => `rgb(${t},0,0)` };

type FetchCall = { url: string; init?: RequestInit };
let fetchCalls: FetchCall[] = [];

const installFetch = (ownerSettings: Record<string, unknown> | null) => {
    fetchCalls = [];
    vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string, init?: RequestInit) => {
            fetchCalls.push({ url, init });
            if (url.endsWith('/settings') && (!init || !init.method)) {
                // GET /dataset/{id}/settings is owner-only.
                if (ownerSettings === null) {
                    return {
                        ok: false,
                        status: 401,
                        json: async () => ({ detail: 'nope' }),
                    };
                }
                return {
                    ok: true,
                    status: 200,
                    json: async () => ({ settings: ownerSettings }),
                };
            }
            return {
                ok: true,
                status: 200,
                json: async () => ({ settings: {} }),
            };
        })
    );
};

const signIn = (id: string) => {
    mockSessionRef.current = {
        data: { user: { id } },
        status: 'authenticated',
    };
};
const signOut = () => {
    mockSessionRef.current = { data: null, status: 'unauthenticated' };
};

const mount = () =>
    render(
        <Settings
            dataset={dataset}
            data={[]}
            setData={() => {}}
            colorSchemes={colorSchemes}
            metadata={metadata}
        />
    );

beforeEach(() => {
    useVisualizationConfigStore.getState().resetToDefaults();
});

afterEach(() => {
    vi.unstubAllGlobals();
});

// --- Dataset Details -------------------------------------------------------

describe('Settings: Dataset Details (ADR-079)', () => {
    it('is collapsed by default and expands to the grouped summary', async () => {
        signOut();
        installFetch(null);
        mount();

        const toggle = screen.getByRole('button', { name: /Dataset Details/ });
        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        expect(screen.queryByTestId('dataset-details')).toBeNull();

        fireEvent.click(toggle);
        expect(toggle).toHaveAttribute('aria-expanded', 'true');
        const body = screen.getByTestId('dataset-details');
        expect(within(body).getByText('Papers')).toBeInTheDocument();

        // The record's (public, redacted) settings are what a non-owner sees.
        const source = within(body).getByRole('region', { name: 'Source' });
        expect(
            within(source).getByText('Spreadsheet (CSV / Google Sheet)')
        ).toBeInTheDocument();
        expect(
            within(source).getByText('v2 engine (job queue, pgvector)')
        ).toBeInTheDocument();
        expect(within(source).getByText('1,200')).toBeInTheDocument();

        const models = within(body).getByRole('region', { name: 'Models' });
        expect(
            within(models).getByText('text-embedding-3-small')
        ).toBeInTheDocument();

        const topics = within(body).getByRole('region', {
            name: 'Topics & clusters',
        });
        expect(
            within(topics).getByText('Top-down (cluster first, LLM-labelled)')
        ).toBeInTheDocument();
        expect(
            within(topics).getByText('HDBSCAN (density, automatic k)')
        ).toBeInTheDocument();

        const viewing = within(body).getByRole('region', {
            name: 'Viewing defaults',
        });
        expect(within(viewing).getByText('year')).toBeInTheDocument();
        expect(within(viewing).getByText('Cluster')).toBeInTheDocument();

        fireEvent.click(toggle);
        expect(screen.queryByTestId('dataset-details')).toBeNull();
    });

    it("layers the owner's live settings over the record", async () => {
        signIn(OWNER_ID);
        installFetch({
            ...dataset.settings,
            default_color_by: 'region',
            hdbscan_min_samples: 9,
        });
        mount();

        fireEvent.click(
            screen.getByRole('button', { name: /Dataset Details/ })
        );
        const body = screen.getByTestId('dataset-details');
        await waitFor(() => {
            const viewing = within(body).getByRole('region', {
                name: 'Viewing defaults',
            });
            expect(within(viewing).getByText('region')).toBeInTheDocument();
        });
        const topics = within(body).getByRole('region', {
            name: 'Topics & clusters',
        });
        expect(within(topics).getByText('9')).toBeInTheDocument();
    });
});

// --- Default Colouring -----------------------------------------------------

describe('Settings: Default Colouring (ADR-079)', () => {
    it('is hidden from non-owners', () => {
        signOut();
        installFetch(null);
        mount();
        expect(screen.queryByLabelText('Default colouring')).toBeNull();
    });

    it('is hidden from a signed-in viewer who is not the owner', () => {
        signIn('99');
        installFetch(null);
        mount();
        expect(screen.queryByLabelText('Default colouring')).toBeNull();
    });

    it('lets the owner pick Cluster, Group or a real column — never a cosine field', async () => {
        signIn(OWNER_ID);
        installFetch({ ...dataset.settings });
        mount();

        const select = (await screen.findByLabelText(
            'Default colouring'
        )) as HTMLSelectElement;
        const labels = Array.from(select.options).map((o) => o.textContent);
        expect(labels).toEqual(['Cluster', 'Group', 'year', 'region']);
        // Unset on the record → the built-in default is selected.
        expect(select.value).toBe('cluster');
    });

    it('persists the pick through PATCH /settings and applies it at once', async () => {
        signIn(OWNER_ID);
        installFetch({ ...dataset.settings });
        mount();

        const select = (await screen.findByLabelText(
            'Default colouring'
        )) as HTMLSelectElement;
        fireEvent.change(select, { target: { value: 'year' } });

        await waitFor(() => {
            const patch = fetchCalls.find((c) => c.init?.method === 'PATCH');
            expect(patch).toBeDefined();
            expect(patch!.url).toBe(
                `${patch!.url.split('/dataset/')[0]}/dataset/42/settings`
            );
            expect(JSON.parse(String(patch!.init!.body))).toEqual({
                default_color_by: 'year',
            });
        });
        // Applied to this session as the owner's own choice, typed from
        // the metadata list.
        const state = useVisualizationConfigStore.getState();
        expect(state.colorByField).toBe('year');
        expect(state.colorByFieldType).toBe('continuous');
        expect(state.colorBySource).toBe('user');
        expect(select.value).toBe('year');
    });

    it('picking the built-in default stores null (unset)', async () => {
        signIn(OWNER_ID);
        installFetch({ ...dataset.settings, default_color_by: 'region' });
        mount();

        const select = (await screen.findByLabelText(
            'Default colouring'
        )) as HTMLSelectElement;
        await waitFor(() => expect(select.value).toBe('region'));
        fireEvent.change(select, { target: { value: 'cluster' } });

        await waitFor(() => {
            const patch = fetchCalls.find((c) => c.init?.method === 'PATCH');
            expect(JSON.parse(String(patch!.init!.body))).toEqual({
                default_color_by: null,
            });
        });
        expect(useVisualizationConfigStore.getState().colorByField).toBe(
            'cluster'
        );
    });

    it('shows a saved column the dataset no longer carries, disabled', async () => {
        signIn(OWNER_ID);
        installFetch({ ...dataset.settings, default_color_by: 'gone' });
        mount();

        const select = (await screen.findByLabelText(
            'Default colouring'
        )) as HTMLSelectElement;
        await waitFor(() => expect(select.value).toBe(''));
        const stale = Array.from(select.options).find((o) => o.value === '')!;
        expect(stale.disabled).toBe(true);
        expect(stale.textContent).toContain('gone');
    });
});

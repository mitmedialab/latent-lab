/**
 * Multi-select delete on the home screen, mounted end to end against a
 * fetch mock: the per-tile checkbox, the three header buttons and their
 * enabled states, the confirm, the sequential DELETE batch, partial
 * failure — and the single-tile × and tile navigation, which must keep
 * working exactly as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
    act,
    fireEvent,
    render,
    screen,
    waitFor,
    within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import React from 'react';

import type Dataset from '@/types/Dataset';

// --- mocks ---------------------------------------------------------------

const { sessionRef, routerPush, replace } = vi.hoisted(() => ({
    sessionRef: {
        current: { data: null as any, status: 'unauthenticated' as string },
    },
    routerPush: vi.fn(),
    replace: vi.fn(),
}));

vi.mock('next-auth/react', () => ({
    useSession: () => sessionRef.current,
    signOut: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('next/navigation', () => ({
    useRouter: () => ({ push: routerPush, replace }),
    useSearchParams: () => new URLSearchParams(),
}));

vi.mock('@/hooks/useTenantSession', () => ({
    useTenantSession: () => ({
        isLoading: false,
        isTenantUser: false,
        tenantSlug: null,
        tenantExternalId: null,
    }),
}));

vi.mock('@/hooks/useIsAdmin', () => ({
    useIsAdmin: () => false,
}));

// The modals are only mounted when triggered; stub them so this suite does
// not pull their dependency trees.
vi.mock('@/components/InfoModal', () => ({ default: () => null }));
vi.mock('@/components/LoginModal', () => ({ default: () => null }));
vi.mock('@/components/AISettingsModal', () => ({ default: () => null }));

import HomeClient from '@/components/HomeApp';

// --- fixtures -------------------------------------------------------------

const ME = { id: 'u-me', email: 'me@example.org' };

const ds = (over: Partial<Dataset> & { id: number; name: string }): Dataset =>
    ({
        slug: over.name.toLowerCase().replace(/\s+/g, '-'),
        email: ME.email,
        owner_id: ME.id,
        owner_email: ME.email,
        created_at: `2026-01-0${over.id}T00:00:00Z`,
        description: '',
        public: false,
        status: 'complete',
        data_type: 'sheet',
        num_objects: 100 * over.id,
        ...over,
    }) as Dataset;

const FIXTURE: Dataset[] = [
    ds({ id: 1, name: 'Alpha notes' }),
    ds({ id: 2, name: 'Beta build', status: 'processing' }),
    ds({
        id: 3,
        name: 'Gamma public',
        owner_id: 'u-other',
        email: 'o@x',
        public: true,
    }),
    ds({ id: 4, name: 'Delta going', status: 'deleting' }),
    ds({ id: 5, name: 'Zeta archive' }),
];

type Route = (
    url: string,
    init?: RequestInit
) => Response | Promise<Response> | undefined;

const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
    });

let serverDatasets: Dataset[];
let deleteCalls: number[];
let extraRoute: Route | null;

function installFetch() {
    deleteCalls = [];
    extraRoute = null;
    vi.stubGlobal(
        'fetch',
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === 'string' ? input : input.toString();
            const method = (init?.method ?? 'GET').toUpperCase();
            const extra = extraRoute?.(url, init);
            if (extra) return extra;
            if (url.endsWith('/health')) return json({ status: 'ok' });
            if (url.endsWith('/v1/auth/me')) return json({ role: 'user' });
            if (/\/dataset\/\d+\/progress$/.test(url)) {
                return json({
                    step: 2,
                    total_steps: 12,
                    progress: 10,
                    message: 'Working',
                });
            }
            const del = url.match(/\/dataset\/(\d+)$/);
            if (del && method === 'DELETE') {
                const id = Number(del[1]);
                deleteCalls.push(id);
                serverDatasets = serverDatasets.filter((d) => d.id !== id);
                return json({ success: true, dataset_id: id });
            }
            if (url.endsWith('/dataset') && method === 'GET')
                return json(serverDatasets);
            throw new Error(`unexpected fetch ${method} ${url}`);
        })
    );
}

function signIn() {
    sessionRef.current = {
        data: { user: { id: ME.id, email: ME.email } },
        status: 'authenticated',
    };
}

function signOutViewer() {
    sessionRef.current = { data: null, status: 'unauthenticated' };
}

async function mount(initial: Dataset[] = FIXTURE) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
    });
    const utils = render(
        <QueryClientProvider client={client}>
            <HomeClient initialDatasets={initial} />
        </QueryClientProvider>
    );
    // Backend health → dataset fetch → tiles. The SSR list renders at once,
    // then the refetch swaps it for "Loading datasets..." and back, so wait
    // for that round trip before touching anything.
    await waitFor(() =>
        expect(
            vi
                .mocked(fetch)
                .mock.calls.some(
                    ([u, i]) =>
                        String(u).endsWith('/dataset') &&
                        (i?.method ?? 'GET') === 'GET'
                )
        ).toBe(true)
    );
    await waitFor(() =>
        expect(screen.queryByText('Loading datasets...')).toBeNull()
    );
    await waitFor(() =>
        expect(screen.getByText(initial[0].name)).toBeInTheDocument()
    );
    return utils;
}

const checkbox = (name: string) =>
    screen.getByRole('checkbox', { name: `Select ${name} for deletion` });
const queryCheckbox = (name: string) =>
    screen.queryByRole('checkbox', { name: `Select ${name} for deletion` });
const selectAll = () => screen.getByRole('button', { name: 'Select all' });
const deselectAll = () => screen.getByRole('button', { name: 'Deselect all' });
const deleteSelected = () =>
    screen.getByRole('button', { name: /^Delete selected/ });

beforeEach(() => {
    serverDatasets = [...FIXTURE];
    installFetch();
    signIn();
    routerPush.mockReset();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
});

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

// --- tests ----------------------------------------------------------------

describe('HomeApp multi-select delete', () => {
    it('shows no checkboxes and no bulk controls to an anonymous visitor', async () => {
        signOutViewer();
        serverDatasets = FIXTURE.filter((d) => d.public);
        await mount(serverDatasets);
        expect(screen.getByText('Gamma public')).toBeInTheDocument();
        expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
        expect(
            screen.queryByRole('group', { name: 'Bulk dataset actions' })
        ).toBeNull();
    });

    it('renders a checkbox only on owned tiles that are not mid-delete', async () => {
        await mount();
        expect(checkbox('Alpha notes')).toBeInTheDocument();
        expect(checkbox('Beta build')).toBeInTheDocument(); // busy tiles are selectable
        expect(checkbox('Zeta archive')).toBeInTheDocument();
        expect(queryCheckbox('Gamma public')).toBeNull(); // not mine
        expect(queryCheckbox('Delta going')).toBeNull(); // already deleting
        // The mid-delete tile keeps its single × as the retry affordance.
        expect(
            screen.getByRole('button', { name: 'Delete Delta going' })
        ).toBeInTheDocument();
    });

    it('starts with Select all enabled and Deselect all / Delete selected disabled', async () => {
        await mount();
        expect(selectAll()).toBeEnabled();
        expect(deselectAll()).toBeDisabled();
        expect(deleteSelected()).toBeDisabled();
        expect(deleteSelected()).toHaveTextContent('Delete selected');
        expect(deleteSelected()).not.toHaveTextContent('(');
    });

    it('ticking tiles updates the count and the enabled states; Select all / Deselect all round-trip', async () => {
        await mount();
        fireEvent.click(checkbox('Alpha notes'));
        expect(checkbox('Alpha notes')).toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
        expect(deleteSelected()).toBeEnabled();
        expect(deselectAll()).toBeEnabled();
        expect(selectAll()).toBeEnabled(); // two more owned tiles remain unticked

        fireEvent.click(selectAll());
        expect(checkbox('Alpha notes')).toBeChecked();
        expect(checkbox('Beta build')).toBeChecked();
        expect(checkbox('Zeta archive')).toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (3)');
        expect(selectAll()).toBeDisabled();

        fireEvent.click(checkbox('Beta build'));
        expect(checkbox('Beta build')).not.toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (2)');
        expect(selectAll()).toBeEnabled();

        fireEvent.click(deselectAll());
        expect(checkbox('Alpha notes')).not.toBeChecked();
        expect(checkbox('Zeta archive')).not.toBeChecked();
        expect(deleteSelected()).toBeDisabled();
        expect(deselectAll()).toBeDisabled();
    });

    it('Select all is scoped to the search filter, while the selection survives it', async () => {
        await mount();
        const search = screen.getByPlaceholderText('Search datasets...');
        fireEvent.change(search, { target: { value: 'zeta' } });
        expect(screen.queryByText('Alpha notes')).toBeNull();
        fireEvent.click(selectAll());
        expect(checkbox('Zeta archive')).toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
        expect(selectAll()).toBeDisabled();

        fireEvent.change(search, { target: { value: '' } });
        expect(checkbox('Zeta archive')).toBeChecked();
        expect(checkbox('Alpha notes')).not.toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
        expect(selectAll()).toBeEnabled();

        // A selection hidden by the filter still counts and can be cleared.
        fireEvent.change(search, { target: { value: 'alpha' } });
        expect(queryCheckbox('Zeta archive')).toBeNull();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
        expect(deselectAll()).toBeEnabled();
        expect(selectAll()).toBeEnabled();
    });

    it('ticking a checkbox never opens the dataset, while clicking the tile still does', async () => {
        await mount();
        fireEvent.click(checkbox('Alpha notes'));
        expect(routerPush).not.toHaveBeenCalled();
        const tile = checkbox('Alpha notes').closest(
            'div[style*="position: relative"]'
        )!;
        fireEvent.click(within(tile as HTMLElement).getByText('Alpha notes'));
        expect(routerPush).toHaveBeenCalledWith('/alpha-notes');
    });

    it('Delete selected asks once, naming every dataset, and does nothing on cancel', async () => {
        await mount();
        vi.mocked(window.confirm).mockReturnValue(false);
        fireEvent.click(checkbox('Alpha notes'));
        fireEvent.click(checkbox('Beta build'));
        fireEvent.click(deleteSelected());
        expect(window.confirm).toHaveBeenCalledTimes(1);
        const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
        expect(message).toContain('Delete 2 datasets?');
        expect(message).toContain('• Alpha notes');
        expect(message).toContain('• Beta build');
        expect(message).toContain('1 of these is still processing');
        expect(message).toContain('cannot be undone');
        expect(deleteCalls).toEqual([]);
        // Selection kept so the viewer can reconsider.
        expect(checkbox('Alpha notes')).toBeChecked();
        expect(checkbox('Beta build')).toBeChecked();
    });

    it('deletes the selection one DELETE at a time, then refreshes and clears it', async () => {
        await mount();
        const fetchMock = vi.mocked(fetch);
        const listFetchesBefore = fetchMock.mock.calls.filter(
            ([u, i]) =>
                String(u).endsWith('/dataset') && (i?.method ?? 'GET') === 'GET'
        ).length;

        fireEvent.click(checkbox('Alpha notes'));
        fireEvent.click(checkbox('Zeta archive'));
        fireEvent.click(deleteSelected());

        await waitFor(() => expect(deleteCalls).toEqual([1, 5]));
        await waitFor(() =>
            expect(screen.queryByText('Alpha notes')).toBeNull()
        );
        expect(screen.queryByText('Zeta archive')).toBeNull();
        expect(screen.getByText('Beta build')).toBeInTheDocument();
        expect(screen.getByText('Gamma public')).toBeInTheDocument();
        // Overlay gone, list re-fetched, nothing left ticked.
        await waitFor(() =>
            expect(screen.queryByText(/^Deleting /)).toBeNull()
        );
        const listFetchesAfter = fetchMock.mock.calls.filter(
            ([u, i]) =>
                String(u).endsWith('/dataset') && (i?.method ?? 'GET') === 'GET'
        ).length;
        expect(listFetchesAfter).toBeGreaterThan(listFetchesBefore);
        expect(deleteSelected()).toBeDisabled();
        expect(deleteSelected()).not.toHaveTextContent('(');
        expect(checkbox('Beta build')).not.toBeChecked();
    });

    it('shows the batch progress and disables every control while a delete is in flight', async () => {
        await mount();
        let release!: () => void;
        const gate = new Promise<void>((r) => {
            release = r;
        });
        extraRoute = (url, init) => {
            if (
                (init?.method ?? 'GET') === 'DELETE' &&
                url.endsWith('/dataset/1')
            ) {
                return gate.then(() => {
                    deleteCalls.push(1);
                    serverDatasets = serverDatasets.filter((d) => d.id !== 1);
                    return json({ success: true });
                });
            }
            return undefined;
        };

        fireEvent.click(checkbox('Alpha notes'));
        fireEvent.click(checkbox('Zeta archive'));
        fireEvent.click(deleteSelected());

        await screen.findByText('Deleting 1 of 2: "Alpha notes"...');
        expect(selectAll()).toBeDisabled();
        expect(deselectAll()).toBeDisabled();
        expect(deleteSelected()).toBeDisabled();
        expect(checkbox('Beta build')).toBeDisabled();
        // The single × is a no-op while a delete runs (no second confirm).
        vi.mocked(window.confirm).mockClear();
        fireEvent.click(
            screen.getByRole('button', { name: 'Delete Beta build' })
        );
        expect(window.confirm).not.toHaveBeenCalled();

        await act(async () => {
            release();
        });
        await waitFor(() => expect(deleteCalls).toEqual([1, 5]));
        await waitFor(() =>
            expect(screen.queryByText(/^Deleting /)).toBeNull()
        );
        expect(checkbox('Beta build')).toBeEnabled();
        expect(selectAll()).toBeEnabled();
    });

    it('reports the datasets that failed, keeps them ticked, and deletes the rest', async () => {
        await mount();
        extraRoute = (url, init) => {
            if (
                (init?.method ?? 'GET') === 'DELETE' &&
                url.endsWith('/dataset/2')
            ) {
                deleteCalls.push(2);
                return json(
                    {
                        detail: 'Only the dataset owner can delete this dataset',
                    },
                    403
                );
            }
            return undefined;
        };
        fireEvent.click(selectAll());
        fireEvent.click(deleteSelected());

        await waitFor(() => expect(deleteCalls).toEqual([1, 2, 5]));
        const alert = await screen.findByText(/Failed to delete 1 dataset:/);
        expect(alert).toHaveTextContent(
            '"Beta build": Only the dataset owner can delete this dataset'
        );
        expect(screen.queryByText(/Alpha notes/)).toBeNull();
        expect(screen.queryByText(/Zeta archive/)).toBeNull();
        // Dismiss the overlay; the failed one is still selected for a retry.
        fireEvent.click(screen.getByRole('button', { name: 'OK' }));
        expect(checkbox('Beta build')).toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
    });

    it('drops a ticked dataset from the selection when the refreshed list no longer has it', async () => {
        await mount();
        fireEvent.click(checkbox('Zeta archive'));
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
        // Someone else (another tab, the API) removed it; the next refresh
        // — here, a single-tile delete of Alpha — reconciles the selection.
        serverDatasets = serverDatasets.filter((d) => d.id !== 5);
        fireEvent.click(
            screen.getByRole('button', { name: 'Delete Alpha notes' })
        );
        await waitFor(() => expect(deleteCalls).toEqual([1]));
        await waitFor(() =>
            expect(screen.queryByText('Zeta archive')).toBeNull()
        );
        await waitFor(() => expect(deleteSelected()).toBeDisabled());
        expect(deleteSelected()).not.toHaveTextContent('(');
    });

    it('regression: the single-tile × still confirms and deletes just that dataset', async () => {
        await mount();
        fireEvent.click(checkbox('Zeta archive')); // unrelated selection must be untouched
        fireEvent.click(
            screen.getByRole('button', { name: 'Delete Alpha notes' })
        );
        expect(window.confirm).toHaveBeenCalledTimes(1);
        expect(vi.mocked(window.confirm).mock.calls[0][0]).toContain(
            'Are you sure you want to delete "Alpha notes"?'
        );
        await waitFor(() => expect(deleteCalls).toEqual([1]));
        await waitFor(() =>
            expect(screen.queryByText('Alpha notes')).toBeNull()
        );
        expect(routerPush).not.toHaveBeenCalled();
        expect(checkbox('Zeta archive')).toBeChecked();
        expect(deleteSelected()).toHaveTextContent('Delete selected (1)');
    });

    it('regression: a busy tile still offers stop-and-delete through its ×', async () => {
        await mount();
        fireEvent.click(
            screen.getByRole('button', { name: 'Delete Beta build' })
        );
        expect(vi.mocked(window.confirm).mock.calls[0][0]).toContain(
            '"Beta build" is still processing'
        );
        await waitFor(() => expect(deleteCalls).toEqual([2]));
    });
});

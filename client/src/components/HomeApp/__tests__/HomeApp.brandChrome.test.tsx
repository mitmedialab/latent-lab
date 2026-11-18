/**
 * The home screen per brand (ADR-074). On Algorithmic Mirror it is its own
 * screen (mirror-design/mirror-home.html): the black wallpaper, the Gridular
 * wordmark header, "Your mirrors" as glass tiles, and the privacy +
 * non-affiliation foot. On the platform build
 * none of that renders and the copy is unchanged. The registry is mocked
 * with a switchable brand so both builds mount from one file; the
 * bulk-delete suite beside this one covers the tiles' behaviour.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import React from 'react';

import type Dataset from '@/types/Dataset';

const { brandRef } = vi.hoisted(() => ({
    brandRef: { current: 'platform' as 'platform' | 'mirror' | 'filescape' },
}));

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return {
        ...mod,
        get ACTIVE_BRAND() {
            return mod.BRAND_REGISTRY[brandRef.current];
        },
    };
});

vi.mock('next-auth/react', () => ({
    useSession: () => ({ data: null, status: 'unauthenticated' }),
    signOut: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('next/navigation', () => ({
    useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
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

vi.mock('@/components/InfoModal', () => ({ default: () => null }));
vi.mock('@/components/LoginModal', () => ({ default: () => null }));
vi.mock('@/components/AISettingsModal', () => ({ default: () => null }));

import HomeClient from '@/components/HomeApp';
import { PLATFORM_DISCLAIMER } from '@/lib/brand/mirror/cloud';

const FIXTURE: Dataset[] = [
    {
        id: 7,
        name: 'Algorithmic Mirror: 20250708-neat-panda-wup6',
        slug: '20250708-neat-panda-wup6',
        email: 'o@x',
        owner_id: 'u-other',
        owner_email: 'o@x',
        created_at: '2025-07-08T00:00:00Z',
        description: '',
        public: true,
        status: 'complete',
        data_type: 'sheet',
        num_objects: 2000,
    } as unknown as Dataset,
];

const json = (body: unknown) =>
    new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
    });

beforeEach(() => {
    vi.stubGlobal(
        'fetch',
        vi.fn(async (input: RequestInfo | URL) => {
            const url = typeof input === 'string' ? input : input.toString();
            if (url.endsWith('/health')) return json({ status: 'ok' });
            if (url.endsWith('/v1/auth/me')) return json({ role: 'user' });
            if (url.endsWith('/dataset')) return json(FIXTURE);
            throw new Error(`unexpected fetch ${url}`);
        })
    );
});

afterEach(() => {
    vi.unstubAllGlobals();
    brandRef.current = 'platform';
});

async function mount() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const utils = render(
        <QueryClientProvider client={client}>
            <HomeClient initialDatasets={FIXTURE} />
        </QueryClientProvider>
    );
    // The SSR list renders at once, then the refetch swaps it for the loading
    // line and back. Wait for that round trip, or an assertion can land in
    // the gap (it did on a slow CI runner).
    await waitFor(() =>
        expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).endsWith('/dataset'))).toBe(true)
    );
    await waitFor(() => expect(screen.queryByText(/^Loading (datasets|landscapes)\.\.\.$/)).toBeNull());
    // Mirror shows the name without the server's "Algorithmic Mirror: " prefix.
    await waitFor(() => expect(screen.getByText(/20250708-neat-panda-wup6$/)).toBeInTheDocument());
    return utils;
}

// The tiles format the count in the runtime's locale (`toLocaleString()`),
// which is not en-US on every CI runner.
const COUNT = (2000).toLocaleString();

describe('home screen on the Algorithmic Mirror build', () => {
    beforeEach(() => {
        brandRef.current = 'mirror';
    });

    it('is its own screen: Gridular wordmark in the header, "Mirrors" heading, no platform grid', async () => {
        const { container } = await mount();
        expect(screen.getByRole('link', { name: 'Algorithmic Mirror' })).toHaveAttribute('href', '/');
        expect(screen.getByRole('heading', { level: 1, name: 'Mirrors' })).toBeInTheDocument();
        expect(container.querySelector('em')).toBeNull();
        expect(screen.queryByText('csv · sheet · folder · url')).toBeNull();
        expect(screen.queryByPlaceholderText('Search datasets...')).toBeNull();
    });

    it('draws the black wallpaper backdrop (no aurora, no grain)', async () => {
        const { container } = await mount();
        expect(container.querySelector('.am-atmosphere')).not.toBeNull();
        expect(container.querySelector('.am-grain')).toBeNull();
    });

    it('shows each mirror as a tile with its display name and video count', async () => {
        await mount();
        const tile = screen.getByRole('article', { name: '20250708-neat-panda-wup6' });
        expect(within(tile).getByText('2,000')).toBeInTheDocument();
        expect(within(tile).getByText('videos')).toBeInTheDocument();
        // Not the signed-in viewer's mirror: no rename, no delete.
        expect(within(tile).queryByRole('button', { name: /Rename/ })).toBeNull();
        expect(within(tile).queryByRole('button', { name: 'Delete' })).toBeNull();
    });

    it('offers a new mirror, sign in and the guide (About lives inside it)', async () => {
        await mount();
        expect(screen.getByRole('button', { name: 'New mirror +' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Guide' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'About' })).not.toBeInTheDocument();
    });

    it('closes on the privacy line and the non-affiliation line', async () => {
        await mount();
        const foot = screen.getByRole('contentinfo');
        expect(within(foot).getByText(/Your files build your mirror and nothing else/)).toBeInTheDocument();
        expect(within(foot).getByText(PLATFORM_DISCLAIMER)).toBeInTheDocument();
    });
});

describe('home screen on the platform build', () => {
    it('is the platform brand, with none of the Mirror chrome', async () => {
        const { container } = await mount();
        expect(screen.getByText('Latent Lab')).toBeInTheDocument();
        expect(container.querySelector('em')).toBeNull();
        expect(container.querySelector('.am-atmosphere')).toBeNull();
        expect(screen.queryByRole('contentinfo')).toBeNull();
        expect(screen.getByText('csv · sheet · folder · url')).toBeInTheDocument();
        expect(screen.getByText('UPLOAD')).toBeInTheDocument();
        expect(screen.getByText('LOGIN')).toBeInTheDocument();
        expect(screen.getByText('ABOUT')).toBeInTheDocument();
        expect(screen.getByPlaceholderText('Search datasets...')).toBeInTheDocument();
        expect(screen.getByText(`Points: ${COUNT}`)).toBeInTheDocument();
        expect(screen.getByText(/^1\s+dataset$/)).toBeInTheDocument();
        expect(screen.queryByText(PLATFORM_DISCLAIMER)).toBeNull();
    });
});

describe('home screen on the filescape build', () => {
    beforeEach(() => {
        brandRef.current = 'filescape';
    });

    it('speaks of landscapes and files, in sentence case, with the lower-case wordmark', async () => {
        const { container } = await mount();
        expect(screen.getByText('filescape')).toBeInTheDocument();
        expect(screen.getByText(/^1\s+landscape$/)).toBeInTheDocument();
        expect(screen.getByPlaceholderText('Search landscapes...')).toBeInTheDocument();
        expect(screen.getByText('folder · mail')).toBeInTheDocument();
        expect(screen.getByText('New landscape')).toBeInTheDocument();
        expect(screen.getByText('Sign in')).toBeInTheDocument();
        expect(screen.getByText('About')).toBeInTheDocument();
        expect(screen.getByText(`${COUNT} files`)).toBeInTheDocument();
        // None of the platform's or Mirror's wording.
        expect(screen.queryByText('UPLOAD')).toBeNull();
        expect(screen.queryByText('LOGIN')).toBeNull();
        expect(screen.queryByText(/Points:/)).toBeNull();
        expect(container.textContent).not.toMatch(/Filescape|Latent Lab|dataset/);
        expect(container.querySelector('.am-atmosphere')).toBeNull();
    });
});

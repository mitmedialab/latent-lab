/**
 * The home screen per brand (ADR-074). On Algorithmic Mirror it wears the
 * landing: the aurora backdrop, the serif wordmark with its italic violet
 * word, the landing's call to action on the upload tile, and the "reads
 * exports from" band with the non-affiliation line. On the platform build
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
    await waitFor(() => expect(screen.queryByText('Loading datasets...')).toBeNull());
    await waitFor(() =>
        expect(screen.getByText('Algorithmic Mirror: 20250708-neat-panda-wup6')).toBeInTheDocument()
    );
    return utils;
}

describe('home screen on the Algorithmic Mirror build', () => {
    beforeEach(() => {
        brandRef.current = 'mirror';
    });

    it('sets the wordmark as the landing headline: serif, one italic word', async () => {
        const { container } = await mount();
        const em = container.querySelector('em');
        expect(em).not.toBeNull();
        expect(em).toHaveTextContent('Mirror');
        expect(em!.parentElement).toHaveTextContent('Algorithmic Mirror');
    });

    it('draws the black wallpaper backdrop behind the grid (no aurora, no grain)', async () => {
        const { container } = await mount();
        expect(container.querySelector('.am-atmosphere')).not.toBeNull();
        expect(container.querySelector('.am-grain')).toBeNull();
    });

    it('names the three exports on the upload tile and uses the landing call to action', async () => {
        await mount();
        expect(screen.getByText('youtube · tiktok · netflix')).toBeInTheDocument();
        expect(screen.getByText('Upload your data')).toBeInTheDocument();
        expect(screen.queryByText(/csv · sheet · folder · url/)).toBeNull();
    });

    it('pins the landing band at the foot: reads exports from, the three platforms, the disclaimer', async () => {
        await mount();
        const band = screen.getByRole('contentinfo');
        expect(within(band).getByText('reads exports from')).toBeInTheDocument();
        for (const name of ['YouTube', 'TikTok', 'Netflix']) {
            expect(within(band).getByText(name)).toBeInTheDocument();
        }
        expect(within(band).getByText(PLATFORM_DISCLAIMER)).toBeInTheDocument();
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
        expect(screen.queryByText(PLATFORM_DISCLAIMER)).toBeNull();
    });
});

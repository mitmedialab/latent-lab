import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import Settings from '@/components/Settings';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import Dataset from '@/types/Dataset';

// A filescape Mail landscape draws a card for each message in view and has
// no tiles to force, so the panel offers no Show Thumbnails switch there
// (ADR-082 addendum). File landscapes, and every other build, keep it.

const { brandRef } = vi.hoisted(() => ({ brandRef: { slug: 'filescape' } }));

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/lib/brand/registry')>();
    return {
        ...actual,
        ACTIVE_BRAND: new Proxy(actual.ACTIVE_BRAND, {
            get: (target, key) => (key === 'slug' ? brandRef.slug : (target as any)[key]),
        }),
    };
});
vi.mock('next-auth/react', () => ({
    useSession: () => ({ data: null, status: 'unauthenticated' }),
}));
vi.mock('next/navigation', () => ({
    useSearchParams: () => new URLSearchParams(''),
}));
vi.mock('@/hooks/useDatasetUpdates', () => ({
    useDatasetUpdates: () => ({ rerunUMAP: vi.fn() }),
}));

const datasetOf = (source_type: string) =>
    ({
        id: 3,
        name: 'Landscape',
        slug: 'landscape',
        owner_id: '7',
        data_type: 'live_folder',
        source_type,
        num_objects: 100,
        settings: { engine: 'v2' },
    }) as unknown as Dataset;

const mount = (dataset: Dataset) =>
    render(
        <Settings
            dataset={dataset}
            data={[]}
            setData={() => {}}
            colorSchemes={{ Rainbow: (t: number) => `rgb(${t},0,0)` }}
            metadata={[]}
        />
    );

beforeEach(() => {
    brandRef.slug = 'filescape';
    useVisualizationConfigStore.getState().resetToDefaults();
    vi.stubGlobal(
        'fetch',
        vi.fn(async () => ({ ok: false, status: 401, json: async () => ({}) }))
    );
});
afterEach(() => {
    vi.unstubAllGlobals();
});

describe('Settings on a mail landscape', () => {
    it('offers no Show Thumbnails switch or size slider on filescape mail', () => {
        mount(datasetOf('apple_mail'));
        expect(screen.queryByLabelText('Show Thumbnails')).toBeNull();
        expect(screen.queryByLabelText(/Thumbnail Size/)).toBeNull();
        // The rest of the map options are still there.
        expect(screen.getByLabelText('Snap to Grid')).toBeTruthy();
    });

    it('keeps both for a filescape file landscape', () => {
        mount(datasetOf('folder'));
        expect(screen.getByLabelText('Show Thumbnails')).toBeTruthy();
        expect(screen.getByLabelText(/Thumbnail Size/)).toBeTruthy();
    });

    it('keeps both on the platform build, whatever the source', () => {
        brandRef.slug = 'platform';
        mount(datasetOf('apple_mail'));
        expect(screen.getByLabelText('Show Thumbnails')).toBeTruthy();
    });

    it('offers Show Threads on a mail landscape only, on by default', () => {
        mount(datasetOf('apple_mail'));
        const toggle = screen.getByLabelText('Show Threads') as HTMLInputElement;
        expect(toggle.checked).toBe(true);
        fireEvent.click(toggle);
        expect(useVisualizationConfigStore.getState().showThreads).toBe(false);
    });

    it('has no Show Threads switch for a file landscape', () => {
        mount(datasetOf('folder'));
        expect(screen.queryByLabelText('Show Threads')).toBeNull();
    });
});

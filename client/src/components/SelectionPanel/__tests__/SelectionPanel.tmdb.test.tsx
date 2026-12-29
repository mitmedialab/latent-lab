// @vitest-environment jsdom
/**
 * On a Mirror deployment a Netflix row's title and poster come from TMDB, so
 * the selection panel carries TMDB's attribution under it; YouTube and TikTok
 * rows, and every other brand, do not (docs/third-party-terms.md).
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

vi.mock('../NearbyItems', () => ({ default: () => null }));
vi.mock('@/hooks/useIsMobile', () => ({
    useIsMobile: () => ({ isMobileLandscape: false }),
}));
vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.mirror };
});

import SelectionPanel from '../index';
import { MIRROR_ABOUT } from '@/lib/brand/mirror/about';

const dataset: any = {
    id: 3,
    name: 'My mirror',
    data_type: 'csv',
    settings: {},
};

function mount(group: string) {
    const item: any = {
        id: 1,
        title: 'Some title',
        text: 'A short phrase.',
        group,
        datasetId: 3,
    };
    return render(
        <SelectionPanel
            sidebarObject={item}
            colorMap={new Map()}
            datasetColorMap={new Map()}
            groupByDataset={false}
            selectedDataset={dataset}
            allDatasets={[]}
        />
    );
}

afterEach(cleanup);

describe('SelectionPanel TMDB attribution on Mirror', () => {
    it('carries the TMDB notice under a Netflix row', () => {
        mount('Netflix');
        expect(screen.getByText(MIRROR_ABOUT.tmdbNotice)).toBeInTheDocument();
    });

    it('does not attribute YouTube or TikTok rows to TMDB', () => {
        mount('YouTube');
        expect(screen.queryByText(MIRROR_ABOUT.tmdbNotice)).toBeNull();
        cleanup();
        mount('TikTok');
        expect(screen.queryByText(MIRROR_ABOUT.tmdbNotice)).toBeNull();
    });
});

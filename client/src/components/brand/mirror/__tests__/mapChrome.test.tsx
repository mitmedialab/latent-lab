/**
 * Algorithmic Mirror map chrome (ADR-074) — what the map's React chrome
 * says and keys on when the build is the Mirror brand. The registry is
 * mocked to Mirror for this whole file; `platformChrome.test.tsx` is the
 * same surface on the default (platform) build.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/brand/registry', async (importOriginal) => {
    const mod = await importOriginal<typeof import('@/lib/brand/registry')>();
    return { ...mod, ACTIVE_BRAND: mod.BRAND_REGISTRY.mirror };
});

import TopNav from '@/components/TopNav';
import Search from '@/components/Search';
import Loading from '@/components/Loading';
import Legend from '@/components/Legend';
import MirrorClusterInspector from '@/components/brand/mirror/ClusterInspector';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import Data from '@/types/Data';

// --- fixtures ------------------------------------------------------------

/** Three YouTube videos and one TikTok, mid-month dates (zone-safe). */
const points = (): Data[] =>
    (
        [
            [1, 'YouTube', '2019-03-15T12:00:00Z', 'woodworking project builds'],
            [2, 'YouTube', '2023-01-15T12:00:00Z', 'woodworking project builds'],
            [3, 'YouTube', '2026-09-15T12:00:00Z', 'nature documentary series'],
            [4, 'TikTok', '2024-06-15T12:00:00Z', 'nature documentary series'],
        ] as Array<[number, string, string, string]>
    ).map(([id, group, date, cluster_topic]) => ({
        id,
        object_id: id,
        x: id,
        y: -id,
        title: `v${id}`,
        group,
        date,
        cluster_topic,
        cluster: cluster_topic === 'nature documentary series' ? 1 : 0,
        dataset_id: 1,
        reducer_id: 1,
        sisters: 0,
    })) as unknown as Data[];

const topNavProps = {
    selectedDataset: {
        id: 1,
        name: 'Algorithmic Mirror: 20250314-amber-lake-q7x2',
        slug: '20250314-amber-lake-q7x2',
    } as any,
    allDatasets: [],
    selectedDatasets: [],
    setSelectedDatasets: () => {},
    addDatasets: () => {},
    loadingNewDatasets: false,
    syncStatus: 'synced' as const,
    processingProgress: null,
};

beforeEach(() => {
    useVisualizationDataStore.getState().resetStore();
    useVisualizationConfigStore.getState().resetToDefaults();
    useVisualizationSelectionStore.getState().setSelectedGroups(new Set([]));
    useUIPanelStore.getState().setSelectionPanelOpen(false);
    useUIPanelStore.getState().setSummaryHeight(0);
});

// --- colouring default ---------------------------------------------------

describe('mirror: dots open coloured by platform', () => {
    it('the store defaults to the "group" field and resets back to it', () => {
        expect(useVisualizationConfigStore.getState().colorByField).toBe('group');
        useVisualizationConfigStore.getState().setColorByField('cluster', null);
        expect(useVisualizationConfigStore.getState().colorByField).toBe('cluster');
        useVisualizationConfigStore.getState().resetToDefaults();
        expect(useVisualizationConfigStore.getState().colorByField).toBe('group');
    });
});

// --- top nav ---------------------------------------------------------------

describe('mirror: top nav crumb and readout', () => {
    it('names the brand once, drops the server prefix, counts videos with the range', () => {
        useVisualizationDataStore.getState().initializeData(points());
        render(<TopNav {...topNavProps} />);

        expect(screen.getByText('Algorithmic Mirror')).toBeInTheDocument();
        expect(screen.getByText('20250314-amber-lake-q7x2')).toBeInTheDocument();
        expect(screen.queryByText(/Algorithmic Mirror:/)).not.toBeInTheDocument();
        expect(screen.getByText('4 videos · mar 2019 → sep 2026')).toBeInTheDocument();
        expect(screen.queryByText(/Items:/)).not.toBeInTheDocument();
    });

    it('while streaming, counts loaded of total and waits for the range', () => {
        useVisualizationDataStore.getState().initializeData(points().slice(0, 2));
        render(<TopNav {...topNavProps} streamTotal={10} isStreaming={true} />);

        expect(screen.getByText('2 of 10 videos')).toBeInTheDocument();
        expect(
            screen.getByRole('progressbar', { name: 'Dataset load progress' })
        ).toBeInTheDocument();
    });

    it('leaves a name without the prefix alone', () => {
        useVisualizationDataStore.getState().initializeData([]);
        render(
            <TopNav
                {...topNavProps}
                selectedDataset={{ id: 2, name: 'Sample map', slug: 'sample' } as any}
            />
        );
        expect(screen.getByText('Sample map')).toBeInTheDocument();
        expect(screen.getByText('0 videos')).toBeInTheDocument();
    });
});

// --- search ----------------------------------------------------------------

describe('mirror: search copy', () => {
    it('asks by meaning, and by keyword in keyword mode', () => {
        render(<Search dataset={{ id: 1 } as any} />);
        expect(
            screen.getByPlaceholderText('search your history by meaning…')
        ).toBeInTheDocument();
        fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Keyword' } });
        expect(
            screen.getByPlaceholderText('filter your history by keyword…')
        ).toBeInTheDocument();
    });
});

// --- loading veil ------------------------------------------------------------

describe('mirror: loading veil', () => {
    it('sets the wordmark in serif with the italic word and the brand tagline', () => {
        render(<Loading loaded={false} setLoadingModalOpen={() => {}} />);
        const heading = screen.getByRole('heading', { level: 1 });
        expect(heading).toHaveTextContent('Algorithmic Mirror');
        expect(heading.className).toContain('am-serif');
        expect(heading.querySelector('em')?.textContent).toBe('Mirror');
        expect(
            screen.getByText('See the reflection of your digital diet.')
        ).toBeInTheDocument();
        expect(
            screen.queryByText('Knowledge exploration powered by artificial intelligence')
        ).not.toBeInTheDocument();
    });
});

// --- legend ----------------------------------------------------------------

describe('mirror: legend', () => {
    beforeEach(() => {
        // The legend measures itself (jsdom has no ResizeObserver) and reads
        // as a touch device at jsdom's 1024px default (useIsMobile), which
        // would collapse it; make the viewport a desktop one.
        if (!('ResizeObserver' in globalThis)) {
            (globalThis as any).ResizeObserver = class {
                observe() {}
                unobserve() {}
                disconnect() {}
            };
        }
        Object.defineProperty(window, 'innerWidth', {
            value: 1440,
            configurable: true,
            writable: true,
        });
    });

    it('calls the group colouring "Platform", captions it, and glyphs the platform rows', () => {
        useVisualizationDataStore.getState().initializeData(points());
        const { container } = render(
            <Legend
                groupByDataset={false}
                allDatasets={[]}
                colorSchemes={{ Rainbow: () => 'rgb(10, 20, 30)' }}
                metadata={[]}
                continuousRange={null}
                clusterLabels={[]}
            />
        );

        // The "Color by" label is not wired to the select (no htmlFor), so
        // the select has no accessible name; it is the panel's first select.
        const colorBy = container.querySelector('select') as HTMLSelectElement;
        expect(colorBy).toHaveValue('group');
        expect(
            Array.from(colorBy.querySelectorAll('option')).map((o) => o.textContent)
        ).toEqual(['Cluster', 'Platform']);

        expect(screen.getByText('dot colour = platform')).toBeInTheDocument();
        expect(screen.getByText('YouTube')).toBeInTheDocument();
        expect(screen.getByText('TikTok')).toBeInTheDocument();
        // One neutral marker per platform row, and the swatch carries its hue
        // for the brand sheet's glow.
        expect(container.querySelectorAll('svg[aria-hidden]')).toHaveLength(2);
        // The markers are plain ink shapes: no platform logo colours.
        for (const glyph of Array.from(container.querySelectorAll('svg[aria-hidden]'))) {
            expect(glyph.outerHTML).not.toMatch(/#(ff0033|ff0050|25f4ee|e50914)/i);
        }
        // Naming the platforms comes with the non-affiliation line.
        expect(screen.getByText(/Not affiliated with, endorsed by, or sponsored by/)).toBeInTheDocument();
        const swatches = Array.from(container.querySelectorAll<HTMLElement>('div[style*="--dot"]'));
        expect(swatches).toHaveLength(2);
        expect(swatches[0].style.getPropertyValue('--dot')).toMatch(/^rgb\(/);
    });

    it('drops the caption and the glyphs when the dots are coloured by cluster', () => {
        useVisualizationDataStore.getState().initializeData(points());
        useVisualizationConfigStore.getState().setColorByField('cluster', null);
        const { container } = render(
            <Legend
                groupByDataset={false}
                allDatasets={[]}
                colorSchemes={{ Rainbow: () => 'rgb(10, 20, 30)' }}
                metadata={[]}
                continuousRange={null}
                clusterLabels={[]}
            />
        );
        expect(screen.queryByText('dot colour = platform')).not.toBeInTheDocument();
        expect(container.querySelectorAll('svg[aria-hidden]')).toHaveLength(0);
        expect(screen.queryByText(/Not affiliated with/)).not.toBeInTheDocument();
        expect(screen.getByText('woodworking project builds')).toBeInTheDocument();
    });
});

// --- cluster inspector -------------------------------------------------------

describe('mirror: cluster inspector', () => {
    it('keys on the platform while the dots are coloured by platform', () => {
        useVisualizationDataStore.getState().initializeData(points());
        useVisualizationSelectionStore.getState().setSelectedGroups(new Set(['YouTube']));
        useUIPanelStore.getState().setSummaryHeight(40);
        const { container } = render(<MirrorClusterInspector />);

        expect(screen.getByText('platform')).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('youtube');
        expect(screen.getByText(/3 videos · 75% of everything/)).toBeInTheDocument();
        expect(screen.getByText('01 of 2')).toBeInTheDocument();
        expect(screen.getByText(/mar 2019 → sep 2026/)).toBeInTheDocument();
        // Sits under the summary panel: 70 (its top) + 40 (its height) + 10.
        expect((container.firstChild as HTMLElement).style.top).toBe('120px');
    });

    it('keys on the cluster phrase when the dots are coloured by cluster', () => {
        useVisualizationDataStore.getState().initializeData(points());
        useVisualizationConfigStore.getState().setColorByField('cluster', null);
        useVisualizationSelectionStore
            .getState()
            .setSelectedGroups(new Set(['nature documentary series']));
        render(<MirrorClusterInspector />);

        expect(screen.getByText('cluster')).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent(
            'nature documentary series'
        );
        expect(screen.getByText(/2 videos · 50% of everything/)).toBeInTheDocument();
        // The split bar is back: YouTube and TikTok share this cluster.
        expect(screen.getByText(/YouTube 50%/)).toBeInTheDocument();
        expect(screen.getByText(/TikTok 50%/)).toBeInTheDocument();
    });

    it('yields to the point panel and renders nothing with no selection', () => {
        useVisualizationDataStore.getState().initializeData(points());
        const { container, rerender } = render(<MirrorClusterInspector />);
        expect(container.firstChild).toBeNull();

        useVisualizationSelectionStore.getState().setSelectedGroups(new Set(['YouTube']));
        useUIPanelStore.getState().setSelectionPanelOpen(true);
        rerender(<MirrorClusterInspector />);
        expect(container.firstChild).toBeNull();
    });
});

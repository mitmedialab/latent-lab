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
import MirrorMapHud from '@/components/brand/mirror/MapHud';
import MirrorMapLabels from '@/components/brand/mirror/MapLabels';
import { summarize } from '@/lib/brand/mirror/clusters';
import { useMirrorMapStore, type MirrorPoint } from '@/stores/useMirrorMapStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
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

// --- map HUD (mirror-design/mirror-map.html) ----------------------------------

/** The points as the map formats and publishes them. */
const mapPoints = (): MirrorPoint[] =>
    points().map((p) => ({
        id: p.object_id,
        x: p.x,
        y: p.y,
        group: p.group,
        date: Date.parse(p.date),
        rawDate: Date.parse(p.date),
        cluster_topic: p.cluster_topic,
        cluster: p.cluster,
    }));

const publish = (hidden: Set<string> = new Set()) => {
    const pts = mapPoints();
    useMirrorMapStore.getState().publish(
        pts,
        summarize(pts, () => true, (i) => hidden.has(pts[i].group))
    );
};

const hudDataset = { id: 1, name: 'Algorithmic Mirror: 20250314-amber-lake-q7x2', slug: 's' } as any;

describe('mirror: map HUD', () => {
    beforeEach(() => {
        useMirrorMapStore.getState().reset();
        useMirrorMapStore.setState({ points: [], overview: null });
        useTimelineStore.getState().resetTimeline();
    });

    it('shows the wordmark, the visible count and the biggest clusters with their split', () => {
        publish();
        render(<MirrorMapHud dataset={hudDataset} />);
        expect(screen.getByRole('link', { name: 'Algorithmic Mirror' })).toBeInTheDocument();
        expect(screen.getByText('videos in 2 clusters')).toBeInTheDocument();
        expect(screen.getByText('Biggest clusters')).toBeInTheDocument();
        // The list row (name, count, split bar); the Ask chip is the other.
        expect(screen.getByRole('button', { name: /Woodworking project builds\s*2/ })).toBeInTheDocument();
        expect(screen.getByPlaceholderText('Search or ask your mirror')).toBeInTheDocument();
        for (const w of ['Free', 'Week', 'Month', 'Year']) {
            expect(screen.getByRole('button', { name: w })).toBeInTheDocument();
        }
    });

    it('platform keys toggle the legend groups and never switch every platform off', () => {
        publish();
        render(<MirrorMapHud dataset={hudDataset} />);
        const yt = screen.getByRole('button', { name: /YouTube/ });
        expect(yt).toHaveAttribute('aria-pressed', 'true');
        fireEvent.click(yt);
        expect(useVisualizationSelectionStore.getState().selectedGroups.has('YouTube')).toBe(true);
        fireEvent.click(screen.getByRole('button', { name: /TikTok/ }));
        fireEvent.click(screen.getByRole('button', { name: /Netflix/ }));
        // The last one left stays on.
        const hidden = useVisualizationSelectionStore.getState().selectedGroups;
        expect(PLATFORMS_ON(hidden)).toBe(1);
    });

    it('picking a cluster shows its detail and asks the map to focus it', () => {
        publish();
        render(<MirrorMapHud dataset={hudDataset} />);
        fireEvent.click(screen.getByRole('button', { name: /Nature documentary series\s*2/ }));
        expect(useMirrorMapStore.getState().selectedCluster).toBe('nature documentary series');
        expect(useMirrorMapStore.getState().camera.cmd).toEqual({ kind: 'focus', key: 'nature documentary series' });
        expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('nature documentary series');
        expect(screen.getByText(/50% of everything you’ve watched/)).toBeInTheDocument();
        expect(screen.getByText('Busiest day')).toBeInTheDocument();
        expect(screen.getByText('Nearby')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(useMirrorMapStore.getState().selectedCluster).toBeNull();
    });

    it('Ask matches cluster names live and hands the question to the chat', () => {
        publish();
        render(<MirrorMapHud dataset={hudDataset} />);
        const input = screen.getByPlaceholderText('Search or ask your mirror');
        fireEvent.change(input, { target: { value: 'woodworking' } });
        expect(Array.from(useMirrorMapStore.getState().matchKeys)).toEqual(['woodworking project builds']);
        fireEvent.submit(input.closest('form')!);
        expect(useSearchQAStore.getState().pendingQuestion).toBe('woodworking');
        expect(useUIPanelStore.getState().qaSelected).toBe(true);
        expect(screen.getByText(/2 videos in 1 cluster, mostly on YouTube/)).toBeInTheDocument();
    });

    it('zoom and fit buttons send camera commands; settings lists names, colour and engine panels', () => {
        publish();
        render(<MirrorMapHud dataset={hudDataset} />);
        fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
        expect(useMirrorMapStore.getState().camera.cmd).toEqual({ kind: 'in' });
        fireEvent.click(screen.getByRole('button', { name: 'Show the whole mirror' }));
        expect(useMirrorMapStore.getState().camera.cmd).toEqual({ kind: 'fit' });
        fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
        fireEvent.click(screen.getByRole('button', { name: 'Mono' }));
        expect(useMirrorMapStore.getState().mono).toBe(true);
        fireEvent.click(screen.getByRole('button', { name: 'Legend' }));
        expect(useMirrorMapStore.getState().enginePanels.has('legend')).toBe(true);
        // The engine's tool rail portals into this slot.
        expect(useMirrorMapStore.getState().toolsHost).not.toBeNull();
    });
});

describe('mirror: map labels', () => {
    it('names the biggest clusters as pills with their count; a click picks the cluster', () => {
        publish();
        const overview = useMirrorMapStore.getState().overview!;
        render(
            <MirrorMapLabels
                clusters={overview.clusters}
                viewState={{ target: [2.5, -2.5, 0], zoom: 5 }}
                width={1440}
                height={900}
            />
        );
        const pill = screen.getByRole('button', { name: /WOODWORKING PROJECT BUILDS/ });
        expect(pill).toHaveTextContent('2');
        fireEvent.click(pill);
        expect(useMirrorMapStore.getState().selectedCluster).toBe('woodworking project builds');
    });
});

const PLATFORMS_ON = (hidden: Set<string | number>) =>
    ['YouTube', 'TikTok', 'Netflix'].filter((n) => !hidden.has(n)).length;

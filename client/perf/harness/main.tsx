// Perf harness entry: mounts the REAL dataset page component
// (components/features/visualization.tsx) with the app's providers against
// the mock API that perf/run.mjs serves through Playwright routes, and
// exposes instrumentation on window.__perf for the driver.
import React, { Profiler } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Deck } from '@deck.gl/core';

import '@/styles/globals.css';
import '@/styles/tailwind.css';

import { ToastProvider } from '@/contexts/ToastContext';
import { ModalProvider } from '@/contexts/ModalContext';
import { WebSocketProvider } from '@/contexts/WebSocketProvider';
import { BrandProvider } from '@/lib/brand/BrandProvider';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import DatasetViz from '@/components/features/visualization';
import api from '@/lib/api';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useMetadataFiltersStore } from '@/stores/useMetadataFiltersStore';
import { useToolSelectionStore } from '@/stores/useToolSelectionStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';

interface Commit {
    label: string;
    id: string;
    phase: string;
    actualDuration: number;
    t: number;
}

const perf: any = {
    label: 'idle',
    commits: [] as Commit[],
    setPropsCount: 0,
    ready: false,
    deck: null as Deck | null,
    stores: {
        data: useVisualizationDataStore,
        timeline: useTimelineStore,
        config: useVisualizationConfigStore,
        selection: useVisualizationSelectionStore,
        loading: useLoadingStateStore,
        searchQA: useSearchQAStore,
        metadataFilters: useMetadataFiltersStore,
        tools: useToolSelectionStore,
        uiPanel: useUIPanelStore,
    },
};
(window as any).__perf = perf;

// ?nodraw=1 skips the main GPU draw pass (picking still runs) so a
// software-GL container measures main-thread JS cost instead of SwiftShader
// rasterising 100k dots per frame. deck's own JS (layer diffing, attribute
// generation, effects) still runs in full.
const NO_DRAW = new URLSearchParams(window.location.search).get('nodraw') === '1';
const drawFilter = ({ isPicking }: { isPicking?: boolean }) => !!isPicking;

// Every render of <Visualization> re-renders <DeckGL>, whose props memo
// calls deck.setProps(...) — so this count equals Visualization renders.
const origSetProps = Deck.prototype.setProps;
Deck.prototype.setProps = function (this: Deck, props: any) {
    perf.setPropsCount += 1;
    perf.deck = this;
    if (NO_DRAW && !props.layerFilter) {
        props = { ...props, layerFilter: drawFilter };
    }
    return origSetProps.call(this, props);
};

const onRender: React.ProfilerOnRenderCallback = (
    id,
    phase,
    actualDuration
) => {
    perf.commits.push({
        label: perf.label,
        id,
        phase,
        actualDuration,
        t: performance.now(),
    });
};

const queryClient = new QueryClient({
    defaultOptions: { queries: { staleTime: 60 * 1000, retry: false } },
});

async function boot() {
    // What the root layout does in the app: the brand CSS and the theme key
    // on <html>, so a branded harness build (PERF_BRAND) renders its chrome.
    document.documentElement.setAttribute('data-brand', ACTIVE_BRAND.slug);
    document.documentElement.setAttribute('data-theme', ACTIVE_BRAND.defaultTheme);
    const slug =
        new URLSearchParams(window.location.search).get('slug') ||
        'synthetic-wind-turbine-patents-120k';
    const [dataset, bounds] = await Promise.all([
        api.get<any>(`/dataset/slug/${slug}`),
        api.get<any>(`/dataset/slug/${slug}/data/bounds`),
    ]);

    // Ready once the full stream has landed and deck reported loaded.
    const total = bounds?.total ?? 0;
    const check = () => {
        const loaded = useVisualizationDataStore.getState().dataPoints.length;
        const vizLoaded = useLoadingStateStore.getState().visualizationLoaded;
        if (loaded >= total && vizLoaded && perf.deck) {
            perf.ready = true;
        } else {
            setTimeout(check, 100);
        }
    };
    setTimeout(check, 100);

    createRoot(document.getElementById('root')!).render(
        <Profiler id="page" onRender={onRender}>
            <BrandProvider>
                <ModalProvider>
                    <WebSocketProvider>
                        <QueryClientProvider client={queryClient}>
                            <ToastProvider>
                                <DatasetViz
                                    dataset={dataset}
                                    dataPoints={[]}
                                    topics={[]}
                                    metadata={[]}
                                    bounds={bounds}
                                    searchParams={{}}
                                />
                            </ToastProvider>
                        </QueryClientProvider>
                    </WebSocketProvider>
                </ModalProvider>
            </BrandProvider>
        </Profiler>
    );
}

boot().catch((err) => {
    console.error('[perf harness] boot failed', err);
    perf.bootError = String(err?.stack || err);
});

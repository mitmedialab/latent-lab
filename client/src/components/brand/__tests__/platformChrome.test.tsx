/**
 * The platform build's map chrome must be untouched by the Algorithmic
 * Mirror restyle (ADR-074): same copy, same defaults. The registry is NOT
 * mocked here — this is the default (`platform`) build, as in CI.
 */
import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

import TopNav from '@/components/TopNav';
import Search from '@/components/Search';
import Loading from '@/components/Loading';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import Data from '@/types/Data';

const points = (): Data[] =>
    [1, 2, 3].map((id) => ({
        id,
        object_id: id,
        x: id,
        y: -id,
        title: `p${id}`,
        group: 'YouTube',
        date: '2019-03-15T12:00:00Z',
        dataset_id: 1,
        reducer_id: 1,
        sisters: 0,
    })) as unknown as Data[];

beforeEach(() => {
    useVisualizationDataStore.getState().resetStore();
    useVisualizationConfigStore.getState().resetToDefaults();
});

describe('platform build: map chrome unchanged', () => {
    it('is the platform brand', () => {
        expect(ACTIVE_BRAND.slug).toBe('platform');
    });

    it('colours by cluster by default and resets to it (ADR-079)', () => {
        expect(useVisualizationConfigStore.getState().colorByField).toBe('cluster');
        useVisualizationConfigStore.getState().setColorByField('group', null);
        useVisualizationConfigStore.getState().resetToDefaults();
        expect(useVisualizationConfigStore.getState().colorByField).toBe('cluster');
    });

    it('top nav shows the full dataset name and "Items: N", no crumb', () => {
        useVisualizationDataStore.getState().initializeData(points());
        render(
            <TopNav
                selectedDataset={
                    { id: 1, name: 'Algorithmic Mirror: kept verbatim', slug: 'x' } as any
                }
                allDatasets={[]}
                selectedDatasets={[]}
                setSelectedDatasets={() => {}}
                addDatasets={() => {}}
                loadingNewDatasets={false}
                syncStatus="synced"
                processingProgress={null}
            />
        );
        expect(screen.getByText('Algorithmic Mirror: kept verbatim')).toBeInTheDocument();
        expect(screen.getByText('Items: 3')).toBeInTheDocument();
        expect(screen.queryByText(/videos/)).not.toBeInTheDocument();
        expect(screen.queryByText('/')).not.toBeInTheDocument();
    });

    it('search keeps its placeholder', () => {
        render(<Search dataset={{ id: 1 } as any} />);
        expect(screen.getByPlaceholderText('Provide a phrase...')).toBeInTheDocument();
    });

    it('loading veil keeps the wordmark and the platform line', () => {
        render(<Loading loaded={false} setLoadingModalOpen={() => {}} />);
        const heading = screen.getByRole('heading', { level: 1 });
        expect(heading).toHaveTextContent('Latent Lab');
        expect(heading.className).not.toContain('am-serif');
        expect(heading.querySelector('em')).toBeNull();
        expect(
            screen.getByText('Knowledge exploration powered by artificial intelligence')
        ).toBeInTheDocument();
    });
});

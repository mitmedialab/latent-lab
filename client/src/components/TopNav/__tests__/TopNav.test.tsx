import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

import TopNav from '@/components/TopNav';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import Data from '@/types/Data';

const makePoints = (n: number): Data[] =>
    Array.from({ length: n }, (_, i) => ({
        id: i + 1,
        object_id: i + 1,
        x: i,
        y: -i,
        title: `p${i}`,
        group: '',
        date: '',
        dataset_id: 1,
        reducer_id: 1,
        sisters: 0,
    })) as unknown as Data[];

const baseProps = {
    selectedDataset: { id: 1, name: 'Quarterly Reading List', slug: 'reading' } as any,
    allDatasets: [],
    selectedDatasets: [],
    setSelectedDatasets: () => {},
    addDatasets: () => {},
    loadingNewDatasets: false,
    syncStatus: 'synced' as const,
    processingProgress: null,
};

describe('TopNav progressive-load indicator', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
    });

    it('shows loaded/total, a progress bar, and the loading spinner while streaming', () => {
        useVisualizationDataStore.getState().initializeData(makePoints(2050));

        render(
            <TopNav {...baseProps} streamTotal={8200} isStreaming={true} />
        );

        expect(screen.getByText('Items: 2,050 / 8,200')).toBeDefined();

        const bar = screen.getByRole('progressbar', {
            name: 'Dataset load progress',
        });
        // 2050 / 8200 = 25%
        expect(bar.getAttribute('aria-valuenow')).toBe('25');
        const fill = bar.firstElementChild
            ?.firstElementChild as HTMLElement;
        expect(fill.style.width).toBe('25%');

        // Checkmark replaced by the spinner with a "loading" caption.
        expect(screen.getByTitle('Loading points… 25%')).toBeDefined();
        expect(screen.getByText('loading')).toBeDefined();
        expect(screen.queryByTitle('Dataset is up to date')).toBeNull();
    });

    it('reverts to plain count and checkmark when streaming completes', () => {
        useVisualizationDataStore.getState().initializeData(makePoints(8200));

        render(
            <TopNav {...baseProps} streamTotal={8200} isStreaming={false} />
        );

        expect(screen.getByText('Items: 8,200')).toBeDefined();
        expect(
            screen.queryByRole('progressbar', { name: 'Dataset load progress' })
        ).toBeNull();
        expect(screen.getByTitle('Dataset is up to date')).toBeDefined();
        expect(screen.queryByText('loading')).toBeNull();
    });

    it('shows no load progress UI when total is unknown (stale server)', () => {
        useVisualizationDataStore.getState().initializeData(makePoints(10));

        render(<TopNav {...baseProps} streamTotal={0} isStreaming={true} />);

        expect(screen.getByText('Items: 10')).toBeDefined();
        expect(
            screen.queryByRole('progressbar', { name: 'Dataset load progress' })
        ).toBeNull();
        expect(screen.getByTitle('Dataset is up to date')).toBeDefined();
    });

    it('lets a server-side reprocess keep its step display over the load caption', () => {
        useVisualizationDataStore.getState().initializeData(makePoints(5));

        render(
            <TopNav
                {...baseProps}
                syncStatus="processing"
                processingProgress={{
                    message: 'Generating embeddings',
                    step: 5,
                    total_steps: 12,
                    progress: 40,
                }}
                streamTotal={100}
                isStreaming={true}
            />
        );

        expect(
            screen.getByTitle('Syncing: Generating embeddings (5/12)')
        ).toBeDefined();
        // The streaming caption yields to the richer reprocess display…
        expect(screen.queryByText('loading')).toBeNull();
        // …but the per-dataset load bar still reflects the stream.
        expect(
            screen.getByRole('progressbar', { name: 'Dataset load progress' })
        ).toBeDefined();
    });
});

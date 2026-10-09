import { describe, it, expect, beforeEach } from 'vitest';
import {
    buildLegendSearchKeys,
    hybridEntryMatches,
    isOutsideLegendSearch,
    legendEntryMatches,
    normalizeLegendQuery,
} from '../legendSearch';
import type { HybridLegendEntry } from '@/components/Visualization/utils/data';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';

const noise = (key: string) => (key === '-1' ? 'noise' : key);

describe('legendEntryMatches', () => {
    it('matches everything on an empty query', () => {
        expect(legendEntryMatches('', 'anything')).toBe(true);
        expect(legendEntryMatches(normalizeLegendQuery('   '), 'x')).toBe(true);
    });

    it('is a case-insensitive substring match on the key', () => {
        const q = normalizeLegendQuery('  Acme ');
        expect(legendEntryMatches(q, 'ACME WIND GMBH')).toBe(true);
        expect(legendEntryMatches(q, 'Acme SE')).toBe(true);
        expect(legendEntryMatches(q, 'ZEPHYR TURBINES AG')).toBe(false);
    });

    it('also matches the display label (noise alias for cluster -1)', () => {
        expect(legendEntryMatches('noi', '-1', noise('-1'))).toBe(true);
        expect(legendEntryMatches('noi', 3, noise('3'))).toBe(false);
    });
});

describe('hybridEntryMatches', () => {
    const header: HybridLegendEntry = {
        isDatasetHeader: true,
        datasetId: 7,
        category: '',
        color: new Uint8Array([1, 2, 3]),
    } as unknown as HybridLegendEntry;
    const row: HybridLegendEntry = {
        isDatasetHeader: false,
        datasetId: 7,
        category: 'offshore',
        color: new Uint8Array([1, 2, 3]),
    } as unknown as HybridLegendEntry;

    it('matches headers on the dataset name only', () => {
        expect(hybridEntryMatches('pat', header, 'Patents')).toBe(true);
        expect(hybridEntryMatches('offshore', header, 'Patents')).toBe(false);
    });

    it('matches category rows on their text or their dataset name', () => {
        expect(hybridEntryMatches('off', row, 'Patents')).toBe(true);
        expect(hybridEntryMatches('pat', row, 'Patents')).toBe(true);
        expect(hybridEntryMatches('onshore', row, 'Patents')).toBe(false);
    });
});

describe('buildLegendSearchKeys', () => {
    const entries: [string | number, unknown][] = [
        ['ACME WIND GMBH', null],
        ['ACME SE', null],
        ['ZEPHYR TURBINES AG', null],
        ['-1', null],
    ];

    it('returns null (no dimming) when the query is blank', () => {
        expect(
            buildLegendSearchKeys('   ', { groupByDataset: false, entries })
        ).toBeNull();
    });

    it('keeps exactly the discrete rows the legend would list', () => {
        const keys = buildLegendSearchKeys('acme', {
            groupByDataset: false,
            entries,
            formatKey: noise,
        });
        expect(keys).toEqual(new Set(['ACME WIND GMBH', 'ACME SE']));
    });

    it('resolves the noise alias through formatKey', () => {
        const keys = buildLegendSearchKeys('noise', {
            groupByDataset: false,
            entries,
            formatKey: noise,
        });
        expect(keys).toEqual(new Set(['-1']));
    });

    it('is an empty set (everything dims) when nothing matches', () => {
        const keys = buildLegendSearchKeys('zzz', { groupByDataset: false, entries });
        expect(keys).toEqual(new Set());
    });

    it('stringifies numeric cluster ids', () => {
        const keys = buildLegendSearchKeys('1', {
            groupByDataset: false,
            entries: [
                [1, null],
                [10, null],
                [2, null],
            ] as [string | number, unknown][],
        });
        expect(keys).toEqual(new Set(['1', '10']));
    });

    it('publishes composite datasetId:category keys in hybrid mode', () => {
        const hybridEntries = [
            { isDatasetHeader: true, datasetId: 1, category: '' },
            { isDatasetHeader: false, datasetId: 1, category: 'offshore' },
            { isDatasetHeader: false, datasetId: 1, category: 'onshore' },
            { isDatasetHeader: true, datasetId: 2, category: '' },
            { isDatasetHeader: false, datasetId: 2, category: 'offshore' },
        ] as unknown as HybridLegendEntry[];
        const names = new Map([
            [1, 'Europe'],
            [2, 'Asia'],
        ]);
        const opts = {
            groupByDataset: true,
            entries: [],
            hybridEntries,
            datasetName: (id: number) => names.get(id) ?? String(id),
        };
        // Category text matches across datasets; headers never carry points.
        expect(buildLegendSearchKeys('offshore', opts)).toEqual(
            new Set(['1:offshore', '2:offshore'])
        );
        // Dataset name keeps every category of that dataset.
        expect(buildLegendSearchKeys('europe', opts)).toEqual(
            new Set(['1:offshore', '1:onshore'])
        );
    });
});

describe('isOutsideLegendSearch', () => {
    it('never dims when no search is active', () => {
        expect(isOutsideLegendSearch(null, 'a')).toBe(false);
        expect(isOutsideLegendSearch(null, null)).toBe(false);
    });

    it('dims keys outside the set and points with no legend key', () => {
        const keys = new Set(['a', '3']);
        expect(isOutsideLegendSearch(keys, 'a')).toBe(false);
        expect(isOutsideLegendSearch(keys, 3)).toBe(false);
        expect(isOutsideLegendSearch(keys, 'b')).toBe(true);
        expect(isOutsideLegendSearch(keys, null)).toBe(true);
        expect(isOutsideLegendSearch(keys, undefined)).toBe(true);
    });
});

describe('useVisualizationSelectionStore.legendSearchKeys', () => {
    beforeEach(() => {
        useVisualizationSelectionStore.getState().clearAllSelections();
    });

    it('starts as null and stores a copy of the published set', () => {
        const store = useVisualizationSelectionStore;
        expect(store.getState().legendSearchKeys).toBeNull();
        const keys = new Set(['x']);
        store.getState().setLegendSearchKeys(keys);
        expect(store.getState().legendSearchKeys).toEqual(new Set(['x']));
        expect(store.getState().legendSearchKeys).not.toBe(keys);
    });

    it('keeps the same reference for an equal set (deck.gl trigger stability)', () => {
        const store = useVisualizationSelectionStore;
        store.getState().setLegendSearchKeys(new Set(['x', 'y']));
        const first = store.getState().legendSearchKeys;
        store.getState().setLegendSearchKeys(new Set(['y', 'x']));
        expect(store.getState().legendSearchKeys).toBe(first);
        store.getState().setLegendSearchKeys(new Set(['x']));
        expect(store.getState().legendSearchKeys).not.toBe(first);
        store.getState().setLegendSearchKeys(null);
        expect(store.getState().legendSearchKeys).toBeNull();
    });

    it('is reset by clearAllSelections', () => {
        const store = useVisualizationSelectionStore;
        store.getState().setLegendSearchKeys(new Set(['x']));
        store.getState().clearAllSelections();
        expect(store.getState().legendSearchKeys).toBeNull();
    });
});

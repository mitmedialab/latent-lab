import { describe, it, expect, beforeEach } from 'vitest';

import { useVisualizationConfigStore } from '../useVisualizationConfigStore';
import { BUILT_IN_COLOR_BY_FIELD } from '@/utils/colorBy';

const state = () => useVisualizationConfigStore.getState();

describe('useVisualizationConfigStore default colouring (ADR-079)', () => {
    beforeEach(() => {
        state().resetToDefaults();
    });

    it('opens on cluster (the built-in default) with default provenance', () => {
        expect(BUILT_IN_COLOR_BY_FIELD).toBe('cluster');
        expect(state().colorByField).toBe('cluster');
        expect(state().colorByFieldType).toBeNull();
        expect(state().colorBySource).toBe('default');
        expect(state().colorByDatasetId).toBeNull();
    });

    it('applies a dataset default when nothing was chosen', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        expect(state().colorByField).toBe('year');
        expect(state().colorByFieldType).toBe('continuous');
        expect(state().colorBySource).toBe('default');
        expect(state().colorByDatasetId).toBe(7);
    });

    it('a viewer choice wins over a later default on the same dataset', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        state().setColorByField('region', 'discrete');
        expect(state().colorBySource).toBe('user');

        // The record re-renders / the metadata list settles: ignored.
        state().applyDefaultColorBy('year', 'continuous', 7);
        expect(state().colorByField).toBe('region');
        expect(state().colorByFieldType).toBe('discrete');
    });

    it('a default for a NEW dataset id always applies', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        state().setColorByField('region', 'discrete');

        state().applyDefaultColorBy('group', null, 8);
        expect(state().colorByField).toBe('group');
        expect(state().colorBySource).toBe('default');
        expect(state().colorByDatasetId).toBe(8);
    });

    it('re-applying the same default is a no-op that keeps the legend order', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        state().setLegendZOrder(['a', 'b']);
        state().setColorRangeOverride({ min: 1, max: 2 });
        state().applyDefaultColorBy('year', 'continuous', 7);
        expect(state().legendZOrder).toEqual(['a', 'b']);
        expect(state().colorRangeOverride).toEqual({ min: 1, max: 2 });
    });

    it('a changed default on the same dataset resets the per-field state', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        state().setLegendZOrder(['a', 'b']);
        state().applyDefaultColorBy('cluster', null, 7);
        expect(state().colorByField).toBe('cluster');
        expect(state().legendZOrder).toBeNull();
        expect(state().colorRangeOverride).toBeNull();
    });

    it('resetToDefaults returns to the built-in default and forgets the dataset', () => {
        state().applyDefaultColorBy('year', 'continuous', 7);
        state().setColorByField('region', 'discrete');
        state().resetToDefaults();
        expect(state().colorByField).toBe('cluster');
        expect(state().colorBySource).toBe('default');
        expect(state().colorByDatasetId).toBeNull();
    });
});

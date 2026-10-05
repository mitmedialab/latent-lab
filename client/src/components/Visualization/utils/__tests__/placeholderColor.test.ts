import { describe, it, expect } from 'vitest';
import { interpolateRainbow } from 'd3-scale-chromatic';
import {
    createColorMap,
    createDatasetColorMap,
    createFormattedData,
    createHybridDatasetColorMap,
    NO_VALUE_COLOR,
    PLACEHOLDER_COLOR_DARK,
    PLACEHOLDER_COLOR_LIGHT,
    placeholderColor,
} from '../data';
import Data from '@/types/Data';

const identity = (v: number) => v;
const BLACK = [0, 0, 0];

const real = (id: number, cluster: number): Data =>
    ({
        id,
        object_id: id,
        x: id,
        y: id,
        group: `g${cluster}`,
        title: `t${id}`,
        date: '',
        dataset_id: 1,
        reducer_id: 1,
        sisters: 0,
        cluster_topic: `topic ${cluster}`,
        cluster,
        hdbscan_cluster: cluster,
        hdbscan_cluster_topic: `htopic ${cluster}`,
        kmeans_cluster_topic: `ktopic ${cluster}`,
    }) as Data;

// What visualization.tsx synthesizes from bounds.overview before the real
// point streams in: a position and an id, nothing to colour by.
const placeholder = (id: number): Data =>
    ({
        id,
        object_id: id,
        x: id,
        y: id,
        group: '',
        title: '',
        date: '',
        dataset_id: 1,
        reducer_id: 0,
        sisters: 0,
        placeholder: true,
    }) as Data;

function format(
    data: Data[],
    streamed: Data[],
    opts: Partial<{
        useClusterTopic: boolean;
        useClustering: boolean;
        colorByField: string;
        theme: string;
        groupByDataset: boolean;
    }> = {}
) {
    const useClusterTopic = opts.useClusterTopic ?? true;
    const useClustering = opts.useClustering ?? false;
    const colorByField = opts.colorByField ?? 'cluster';
    // Colour maps are built from the STORE's points (what has streamed),
    // exactly as useColorMaps does — never from the placeholders.
    const colorMap = createColorMap(
        streamed,
        useClusterTopic,
        useClustering,
        interpolateRainbow,
        colorByField
    );
    const datasetColorMap = createDatasetColorMap(streamed);
    const hybrid = createHybridDatasetColorMap(
        streamed,
        useClusterTopic,
        useClustering,
        colorByField
    );
    return createFormattedData(
        data,
        colorMap,
        datasetColorMap,
        identity,
        identity,
        Infinity,
        opts.groupByDataset ?? false,
        [],
        useClusterTopic,
        useClustering,
        hybrid.colorMap,
        undefined,
        undefined,
        undefined,
        null,
        null,
        opts.theme ?? 'light',
        colorByField,
        'date',
        null
    );
}

const rgb = (c: Uint8Array) => Array.from(c);

describe('overview placeholders never render black', () => {
    it('first frame: no points streamed yet, every placeholder is the loading colour', () => {
        const out = format([placeholder(1), placeholder(2)], []);
        for (const fd of out) {
            expect(rgb(fd.color)).not.toEqual(BLACK);
            expect(rgb(fd.color)).toEqual(rgb(PLACEHOLDER_COLOR_LIGHT));
        }
    });

    it('mid-stream: placeholders keep the loading colour while real points get theirs', () => {
        const streamed = [real(1, 0), real(2, 1)];
        const out = format([...streamed, placeholder(3), placeholder(4)], streamed);
        expect(rgb(out[0].color)).not.toEqual(BLACK);
        expect(rgb(out[1].color)).not.toEqual(BLACK);
        expect(rgb(out[0].color)).not.toEqual(rgb(out[1].color));
        expect(rgb(out[2].color)).toEqual(rgb(PLACEHOLDER_COLOR_LIGHT));
        expect(rgb(out[3].color)).toEqual(rgb(PLACEHOLDER_COLOR_LIGHT));
    });

    it('is theme-aware so it reads as "loading" on dark backgrounds too', () => {
        const out = format([placeholder(1)], [], { theme: 'dark' });
        expect(rgb(out[0].color)).toEqual(rgb(PLACEHOLDER_COLOR_DARK));
        expect(placeholderColor('dark')).toBe(PLACEHOLDER_COLOR_DARK);
        expect(placeholderColor('light')).toBe(PLACEHOLDER_COLOR_LIGHT);
        expect(placeholderColor(undefined)).toBe(PLACEHOLDER_COLOR_LIGHT);
    });

    it.each([
        ['group', { colorByField: 'group' }],
        ['cluster id', { useClusterTopic: false, useClustering: true }],
        ['cluster topic', {}],
        ['multi-dataset hybrid', { groupByDataset: true }],
    ])('holds in %s colour mode', (_label, opts) => {
        const streamed = [real(1, 0)];
        const out = format([...streamed, placeholder(9)], streamed, opts as any);
        expect(rgb(out[1].color)).not.toEqual(BLACK);
    });

    it('a placeholder that carries its cluster record is coloured like its cluster', () => {
        // bounds.overview_clusters lets visualization.tsx stamp the cluster
        // fields on the placeholder; once the colour map knows that
        // category the placeholder takes the real colour (no flash on
        // arrival), and a still-unknown category stays the loading colour.
        const streamed = [real(1, 0), real(2, 1)];
        const known = { ...placeholder(3), cluster: 1, hdbscan_cluster: 1,
            cluster_topic: 'topic 1', hdbscan_cluster_topic: 'htopic 1',
            kmeans_cluster_topic: 'ktopic 1' } as Data;
        const unknown = { ...placeholder(4), cluster: 7, hdbscan_cluster: 7,
            cluster_topic: 'topic 7', hdbscan_cluster_topic: 'htopic 7',
            kmeans_cluster_topic: 'ktopic 7' } as Data;
        const out = format([...streamed, known, unknown], streamed);
        expect(rgb(out[2].color)).toEqual(rgb(out[1].color));
        expect(rgb(out[3].color)).toEqual(rgb(PLACEHOLDER_COLOR_LIGHT));
    });
});

describe('real points with a missing colour field', () => {
    it('fall to the neutral no-value grey, not black', () => {
        // cluster_topic null but not HDBSCAN noise (cluster 3): the colour
        // map has no key for it. Previously the [0,0,0] sentinel.
        const orphan = { ...real(5, 3), cluster_topic: undefined,
            hdbscan_cluster_topic: undefined } as Data;
        const streamed = [real(1, 0), orphan];
        const out = format(streamed, streamed);
        expect(rgb(out[1].color)).toEqual(rgb(NO_VALUE_COLOR));
        expect(rgb(out[1].color)).not.toEqual(BLACK);
    });

    it('HDBSCAN noise still takes the dedicated noise grey', () => {
        const noise = { ...real(6, -1), cluster_topic: undefined,
            hdbscan_cluster_topic: undefined } as Data;
        const streamed = [real(1, 0), noise];
        const out = format(streamed, streamed);
        expect(rgb(out[1].color)).toEqual([156, 163, 175]);
    });
});

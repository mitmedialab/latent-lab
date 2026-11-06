import { describe, expect, it } from 'vitest';

import FormattedData from '../../types/FormattedData';
import {
    buildFillColors,
    buildFilterValues,
    buildLineColors,
    buildLineWidths,
    buildPositions,
    buildRadii,
    createPointCloudData,
    PointColorInputs,
} from '../pointBuffers';

const point = (id: number, extra: Partial<FormattedData> = {}): FormattedData => ({
    id,
    x: id * 10,
    y: id * 20,
    color: Uint8Array.from([10 + id, 20 + id, 30 + id]),
    dataset_id: 1,
    group: 'g',
    date: 1_000_000 + id,
    title: `t${id}`,
    ...extra,
});

const points = [point(1), point(2), point(3), point(4, { sizeScale: 0.5 })];

// The legacy per-point accessors, kept here verbatim as the oracle the
// buffer builders must reproduce for every point.
const legacyFill = (d: FormattedData, inputs: PointColorInputs): number[] => {
    const [r, g, b] = inputs.resolveColor(d);
    const color = [r, g, b, 255];
    if (inputs.isDimmedByLegendSearch(d)) {
        const invisible =
            inputs.isPointHidden(d) ||
            (inputs.selectedObjectIds.size > 0 && !inputs.selectedObjectIds.has(d.id));
        return invisible ? [0, 0, 0, 0] : [213, 213, 213, 150];
    }
    if (
        inputs.qaHighlightSet !== null ||
        inputs.keywordMatchSet !== null ||
        inputs.objectsInListIds.size !== 0
    ) {
        const inQA = inputs.qaHighlightSet !== null && inputs.qaHighlightSet.has(d.id);
        const inKw = inputs.keywordMatchSet !== null && inputs.keywordMatchSet.has(d.id);
        const inList = inputs.objectsInListIds.has(d.id);
        if (inQA || inKw || inList) return color;
        return [213, 213, 213, 213];
    }
    if (inputs.metadataFilteredIds !== null && !inputs.metadataFilteredIds.has(d.id)) {
        return [213, 213, 213, 150];
    }
    if (inputs.selectedObjectIds.size > 0) {
        const o = inputs.selectedObjectIds.has(d.id) && !inputs.isPointHidden(d) ? 255 : 0;
        return [d.color[0], d.color[1], d.color[2], o];
    }
    return inputs.isPointHidden(d) ? [0, 0, 0, 0] : color;
};

const legacyLine = (d: FormattedData, inputs: PointColorInputs): number[] => {
    if (inputs.selectedObjectIds.size > 0) {
        const o = inputs.selectedObjectIds.has(d.id) && !inputs.isPointHidden(d) ? 255 : 0;
        return [o, o, o, o];
    }
    if (inputs.isPointHidden(d)) return [0, 0, 0, 0];
    const [r, g, b] = inputs.resolveColor(d);
    return [r, g, b, 255]; // alpha defaulted by deck.gl for a 3-tuple
};

const baseInputs = (over: Partial<PointColorInputs> = {}): PointColorInputs => ({
    // Shade the base colour so the test can tell "resolved" from "base".
    resolveColor: (d) => [d.color[0] + 100, d.color[1] + 100, d.color[2] + 100],
    isPointHidden: (d) => d.id === 3,
    isDimmedByLegendSearch: () => false,
    qaHighlightSet: null,
    keywordMatchSet: null,
    objectsInListIds: new Set<number>(),
    metadataFilteredIds: null,
    selectedObjectIds: new Set<number>(),
    ...over,
});

const scenarios: Array<[string, PointColorInputs]> = [
    ['plain', baseInputs()],
    ['qa highlight', baseInputs({ qaHighlightSet: new Set([2]) })],
    ['keyword matches', baseInputs({ keywordMatchSet: new Set([1, 3]) })],
    ['manual list', baseInputs({ objectsInListIds: new Set([4]) })],
    ['metadata filter', baseInputs({ metadataFilteredIds: new Set([1, 2]) })],
    ['topic selection', baseInputs({ selectedObjectIds: new Set([2, 3]) })],
    [
        'highlight beats filter and selection',
        baseInputs({
            qaHighlightSet: new Set([1]),
            metadataFilteredIds: new Set([2]),
            selectedObjectIds: new Set([3]),
        }),
    ],
    [
        'filter beats selection',
        baseInputs({ metadataFilteredIds: new Set([2]), selectedObjectIds: new Set([1, 2]) }),
    ],
    // Legend search: 1 and 3 are outside the search; 3 is also hidden.
    ['legend search', baseInputs({ isDimmedByLegendSearch: (d) => d.id === 1 || d.id === 3 })],
    [
        'legend search beats highlight',
        baseInputs({
            isDimmedByLegendSearch: (d) => d.id === 1,
            keywordMatchSet: new Set([1, 2]),
        }),
    ],
    [
        'legend search beats filter',
        baseInputs({
            isDimmedByLegendSearch: (d) => d.id === 2,
            metadataFilteredIds: new Set([1, 2]),
        }),
    ],
    [
        'legend search keeps topic-excluded points invisible',
        baseInputs({
            isDimmedByLegendSearch: (d) => d.id === 1 || d.id === 2,
            selectedObjectIds: new Set([2, 4]),
        }),
    ],
];

describe('pointBuffers', () => {
    it.each(scenarios)('fill colours match the accessor: %s', (_name, inputs) => {
        const buf = buildFillColors(points, inputs);
        expect(buf.length).toBe(points.length * 4);
        points.forEach((d, i) => {
            expect(Array.from(buf.subarray(i * 4, i * 4 + 4))).toEqual(legacyFill(d, inputs));
        });
    });

    it.each(scenarios)('line colours match the accessor: %s', (_name, inputs) => {
        const buf = buildLineColors(points, inputs);
        points.forEach((d, i) => {
            expect(Array.from(buf.subarray(i * 4, i * 4 + 4))).toEqual(legacyLine(d, inputs));
        });
    });

    it('positions use the snapped cell when one exists, else x/y, with z = 0', () => {
        const snap = new Map<number, [number, number]>([[2, [7, 8]]]);
        const buf = buildPositions(points, snap);
        expect(Array.from(buf)).toEqual([10, 20, 0, 7, 8, 0, 30, 60, 0, 40, 80, 0]);
        expect(Array.from(buildPositions(points, null)).slice(3, 6)).toEqual([20, 40, 0]);
    });

    it('filter values carry the timeline value per point', () => {
        expect(Array.from(buildFilterValues(points))).toEqual(points.map((d) => d.date));
    });

    it('radii apply the Size By scale only where present', () => {
        expect(Array.from(buildRadii(points, 8))).toEqual([8, 8, 8, 4]);
    });

    it('line widths outline only the sidebar item', () => {
        expect(Array.from(buildLineWidths(points, 3, 6))).toEqual([0, 0, 6, 0]);
        expect(Array.from(buildLineWidths(points, undefined, 6))).toEqual([0, 0, 0, 0]);
    });

    it('extending a previous buffer for appended rows equals building from scratch', () => {
        const more = [...points, point(5), point(6, { sizeScale: 2 }), point(7)];
        const inputs = baseInputs({ keywordMatchSet: new Set([2, 6]) });
        const snap = new Map<number, [number, number]>([[6, [1, 2]]]);
        const from = points.length;
        expect(
            buildPositions(more, snap, buildPositions(points, snap), from)
        ).toEqual(buildPositions(more, snap));
        expect(
            buildFillColors(more, inputs, buildFillColors(points, inputs), from)
        ).toEqual(buildFillColors(more, inputs));
        expect(
            buildLineColors(more, inputs, buildLineColors(points, inputs), from)
        ).toEqual(buildLineColors(more, inputs));
        expect(buildFilterValues(more, buildFilterValues(points), from)).toEqual(
            buildFilterValues(more)
        );
        expect(buildRadii(more, 8, buildRadii(points, 8), from)).toEqual(buildRadii(more, 8));
        expect(
            buildLineWidths(more, 6, 6, buildLineWidths(points, 6, 6), from)
        ).toEqual(buildLineWidths(more, 6, 6));
        // The previous buffer is left untouched.
        const prev = buildFilterValues(points);
        buildFilterValues(more, prev, from);
        expect(prev.length).toBe(points.length);
    });

    it('the data container exposes length, objects and sized attributes', () => {
        const inputs = baseInputs();
        const data = createPointCloudData(points, {
            positions: buildPositions(points, null),
            fillColors: buildFillColors(points, inputs),
            lineColors: buildLineColors(points, inputs),
            filterValues: buildFilterValues(points),
            radii: buildRadii(points, 8),
            lineWidths: buildLineWidths(points, undefined, 6),
        });
        expect(data.length).toBe(4);
        expect(data.objects).toBe(points);
        expect(data.attributes.getPosition.size).toBe(3);
        expect(data.attributes.getFillColor.value).toBeInstanceOf(Uint8Array);
        expect(data.attributes.getFilterValue.value.length).toBe(4);
    });
});

describe('Algorithmic Mirror dimming (dimAlpha / focusIds)', () => {
    const rgba = (buf: Uint8Array, i: number) => Array.from(buf.subarray(i * 4, i * 4 + 4));

    it('keeps a focused cluster in full colour and every other dot in its own colour, faint', () => {
        const out = buildFillColors(points, baseInputs({ dimAlpha: 30, focusIds: new Set([2]) }));
        expect(rgba(out, 1)).toEqual([112, 122, 132, 255]);
        expect(rgba(out, 0)).toEqual([111, 121, 131, 30]);
    });

    it('dims highlight misses instead of greying them, and leaves hidden dots invisible', () => {
        const out = buildFillColors(
            points,
            baseInputs({
                dimAlpha: 30,
                keywordMatchSet: new Set([1]),
                isPointHidden: (d) => d.id === 3,
            })
        );
        expect(rgba(out, 0)).toEqual([111, 121, 131, 255]);
        expect(rgba(out, 1)).toEqual([112, 122, 132, 30]);
    });

    it('without dimAlpha (every other brand) focusIds is ignored', () => {
        const out = buildFillColors(points, baseInputs({ focusIds: new Set([2]) }));
        expect(rgba(out, 0)).toEqual([111, 121, 131, 255]);
    });
});

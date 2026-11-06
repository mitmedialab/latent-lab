import FormattedData from '../types/FormattedData';

/**
 * Typed-array ("binary attribute") builders for the dot layer.
 *
 * The ScatterplotLayer used to colour / position every point through
 * per-object JS accessors (`getFillColor`, `getLineColor`, `getPosition`,
 * …). deck.gl invokes those once per point per attribute whenever an
 * updateTrigger changes, so a 100k-point map paid ~2 × 100k closure calls
 * (each allocating a colour array, running Set lookups and the HDBSCAN
 * sub-cluster Map chain) on every highlight / selection / colour change.
 *
 * These builders produce the exact same per-point results in one tight
 * loop into a pre-sized typed array that deck.gl uploads verbatim
 * (`data.attributes.<accessor>`), and they are rebuilt only when one of
 * their own inputs changes. The decision order below mirrors the accessor
 * logic it replaced line for line — keep the two in sync.
 */

export type RGB = readonly [number, number, number];
export type SnapPositions = ReadonlyMap<number, readonly [number, number]> | null | undefined;

/**
 * Every builder takes an optional `prev` buffer + `from` index: when the
 * point list only GREW (a progressive-load commit appends rows), the caller
 * passes the previous buffer and the old length, and the builder copies it
 * and fills in the appended rows only. The result is identical to building
 * from scratch (see the tests).
 */
function allocate<T extends Float64Array | Float32Array | Uint8Array>(
    Ctor: new (n: number) => T,
    length: number,
    prev: T | undefined
): T {
    const out = new Ctor(length);
    if (prev) out.set(prev.length <= length ? prev : prev.subarray(0, length));
    return out;
}

/** Everything the dot fill / line colour decisions depend on. */
export interface PointColorInputs {
    /** Base colour with HDBSCAN sub-cluster shading applied (`resolveColor`). */
    resolveColor: (d: FormattedData) => RGB;
    /** Legend category hidden for this point (`isPointHidden`). */
    isPointHidden: (d: FormattedData) => boolean;
    /**
     * Legend search active and this point's category not among the
     * matches (`isDimmedByLegendSearch`). Checked before everything else so
     * the search intersects with every other highlight.
     */
    isDimmedByLegendSearch: (d: FormattedData) => boolean;
    /** Q&A citation highlight (null = inactive). */
    qaHighlightSet: ReadonlySet<number> | null;
    /** Keyword search matches (null = inactive). */
    keywordMatchSet: ReadonlySet<number> | null;
    /** Ids of the manual selection list (empty = inactive). */
    objectsInListIds: ReadonlySet<number>;
    /** Metadata filter survivors (null = no filter). */
    metadataFilteredIds: ReadonlySet<number> | null;
    /** Topic-label selection (empty = no topic selected). */
    selectedObjectIds: ReadonlySet<number>;
    /**
     * Algorithmic Mirror only (ADR-074). When set, a point that would grey
     * out (highlight / filter / legend-search miss) keeps its own colour at
     * this alpha instead, the mock's faint dots behind a focus.
     */
    dimAlpha?: number;
    /** Mirror only: the picked cluster's members; every other point dims. */
    focusIds?: ReadonlySet<number> | null;
}

const GRAY_HIGHLIGHT_OFF: readonly [number, number, number, number] = [213, 213, 213, 213];
const GRAY_FILTERED_OUT: readonly [number, number, number, number] = [213, 213, 213, 150];

/** `[x, y, 0]` per point, snapped when snap-to-grid supplies a cell. */
export function buildPositions(
    points: readonly FormattedData[],
    snapPositions: SnapPositions,
    prev?: Float64Array,
    from = 0
): Float64Array {
    const out = allocate(Float64Array, points.length * 3, prev);
    for (let i = from, j = from * 3; i < points.length; i++, j += 3) {
        const d = points[i];
        const snapped = snapPositions ? snapPositions.get(d.id) : undefined;
        if (snapped) {
            out[j] = snapped[0];
            out[j + 1] = snapped[1];
        } else {
            out[j] = d.x;
            out[j + 1] = d.y;
        }
        // z stays 0
    }
    return out;
}

/** RGBA per point — the dot fill. */
export function buildFillColors(
    points: readonly FormattedData[],
    inputs: PointColorInputs,
    prev?: Uint8Array,
    from = 0
): Uint8Array {
    const {
        resolveColor,
        isPointHidden,
        isDimmedByLegendSearch,
        qaHighlightSet,
        keywordMatchSet,
        objectsInListIds,
        metadataFilteredIds,
        selectedObjectIds,
        dimAlpha,
        focusIds,
    } = inputs;
    const highlightActive =
        qaHighlightSet !== null || keywordMatchSet !== null || objectsInListIds.size !== 0;
    const topicSelected = selectedObjectIds.size !== 0;
    const dims = dimAlpha !== undefined;
    const out = allocate(Uint8Array, points.length * 4, prev);
    const dim = (d: FormattedData, j: number) => {
        const c = resolveColor(d);
        out[j] = c[0];
        out[j + 1] = c[1];
        out[j + 2] = c[2];
        out[j + 3] = dimAlpha as number;
    };
    for (let i = from, j = from * 4; i < points.length; i++, j += 4) {
        const d = points[i];
        const id = d.id;
        // 0. Legend search: a category outside the search greys out — unless
        //    the point is already invisible (legend circle toggled off, or
        //    outside a selected topic's members), in which case it stays so.
        if (isDimmedByLegendSearch(d)) {
            const invisible =
                isPointHidden(d) || (topicSelected && !selectedObjectIds.has(id));
            if (invisible) {
                out[j] = 0;
                out[j + 1] = 0;
                out[j + 2] = 0;
                out[j + 3] = 0;
            } else if (dims) {
                dim(d, j);
            } else {
                out[j] = GRAY_FILTERED_OUT[0];
                out[j + 1] = GRAY_FILTERED_OUT[1];
                out[j + 2] = GRAY_FILTERED_OUT[2];
                out[j + 3] = GRAY_FILTERED_OUT[3];
            }
            continue;
        }
        // 1. An active highlight set (Q&A / keyword / list) keeps members
        //    coloured and greys out everything else.
        if (highlightActive) {
            const inSet =
                (qaHighlightSet !== null && qaHighlightSet.has(id)) ||
                (keywordMatchSet !== null && keywordMatchSet.has(id)) ||
                objectsInListIds.has(id);
            if (inSet) {
                const c = resolveColor(d);
                out[j] = c[0];
                out[j + 1] = c[1];
                out[j + 2] = c[2];
                out[j + 3] = 255;
            } else if (dims) {
                dim(d, j);
            } else {
                out[j] = GRAY_HIGHLIGHT_OFF[0];
                out[j + 1] = GRAY_HIGHLIGHT_OFF[1];
                out[j + 2] = GRAY_HIGHLIGHT_OFF[2];
                out[j + 3] = GRAY_HIGHLIGHT_OFF[3];
            }
            continue;
        }
        // 2. Metadata filters grey out non-matching points.
        if (metadataFilteredIds !== null && !metadataFilteredIds.has(id)) {
            if (dims) {
                dim(d, j);
                continue;
            }
            out[j] = GRAY_FILTERED_OUT[0];
            out[j + 1] = GRAY_FILTERED_OUT[1];
            out[j + 2] = GRAY_FILTERED_OUT[2];
            out[j + 3] = GRAY_FILTERED_OUT[3];
            continue;
        }
        // 3. A topic selection shows only its members, in their BASE colour
        //    (no sub-cluster shading — matches the accessor it replaced).
        if (topicSelected) {
            out[j] = d.color[0];
            out[j + 1] = d.color[1];
            out[j + 2] = d.color[2];
            out[j + 3] = selectedObjectIds.has(id) && !isPointHidden(d) ? 255 : 0;
            continue;
        }
        // 4. Legend hiding.
        if (isPointHidden(d)) {
            out[j] = 0;
            out[j + 1] = 0;
            out[j + 2] = 0;
            out[j + 3] = 0;
            continue;
        }
        if (dims && focusIds && !focusIds.has(id)) {
            dim(d, j);
            continue;
        }
        const c = resolveColor(d);
        out[j] = c[0];
        out[j + 1] = c[1];
        out[j + 2] = c[2];
        out[j + 3] = 255;
    }
    return out;
}

/** RGBA per point — the dot outline. */
export function buildLineColors(
    points: readonly FormattedData[],
    inputs: PointColorInputs,
    prev?: Uint8Array,
    from = 0
): Uint8Array {
    const { resolveColor, isPointHidden, selectedObjectIds } = inputs;
    const topicSelected = selectedObjectIds.size !== 0;
    const out = allocate(Uint8Array, points.length * 4, prev);
    for (let i = from, j = from * 4; i < points.length; i++, j += 4) {
        const d = points[i];
        if (topicSelected) {
            const o = selectedObjectIds.has(d.id) && !isPointHidden(d) ? 255 : 0;
            out[j] = o;
            out[j + 1] = o;
            out[j + 2] = o;
            out[j + 3] = o;
            continue;
        }
        if (isPointHidden(d)) {
            // all zero
            continue;
        }
        const c = resolveColor(d);
        out[j] = c[0];
        out[j + 1] = c[1];
        out[j + 2] = c[2];
        // A 3-component accessor result got alpha 255 from the attribute
        // default; keep that.
        out[j + 3] = 255;
    }
    return out;
}

/** Timeline slider value per point (DataFilterExtension input). */
export function buildFilterValues(
    points: readonly FormattedData[],
    prev?: Float32Array,
    from = 0
): Float32Array {
    const out = allocate(Float32Array, points.length, prev);
    for (let i = from; i < points.length; i++) out[i] = points[i].date;
    return out;
}

/** Dot radius per point: base radius scaled by Size By (when set). */
export function buildRadii(
    points: readonly FormattedData[],
    baseRadius: number,
    prev?: Float32Array,
    from = 0
): Float32Array {
    const out = allocate(Float32Array, points.length, prev);
    for (let i = from; i < points.length; i++) {
        const s = points[i].sizeScale;
        out[i] = s !== undefined ? baseRadius * s : baseRadius;
    }
    return out;
}

/** Outline width per point: `selectedWidth` for the sidebar item, else 0. */
export function buildLineWidths(
    points: readonly FormattedData[],
    selectedId: number | undefined,
    selectedWidth: number,
    prev?: Float32Array,
    from = 0
): Float32Array {
    const out = allocate(Float32Array, points.length, prev);
    if (selectedId === undefined) return out;
    for (let i = from; i < points.length; i++) {
        if (points[i].id === selectedId) out[i] = selectedWidth;
    }
    return out;
}

/** The data container the dot layer hands to deck.gl. */
export interface PointCloudData {
    length: number;
    /** The per-point objects (what picking returns as `info.object`). */
    objects: readonly FormattedData[];
    attributes: {
        getPosition: { value: Float64Array; size: 3 };
        getFillColor: { value: Uint8Array; size: 4 };
        getLineColor: { value: Uint8Array; size: 4 };
        getFilterValue: { value: Float32Array; size: 1 };
        getRadius: { value: Float32Array; size: 1 };
        getLineWidth: { value: Float32Array; size: 1 };
    };
}

export function createPointCloudData(
    objects: readonly FormattedData[],
    buffers: {
        positions: Float64Array;
        fillColors: Uint8Array;
        lineColors: Uint8Array;
        filterValues: Float32Array;
        radii: Float32Array;
        lineWidths: Float32Array;
    }
): PointCloudData {
    return {
        length: objects.length,
        objects,
        attributes: {
            getPosition: { value: buffers.positions, size: 3 },
            getFillColor: { value: buffers.fillColors, size: 4 },
            getLineColor: { value: buffers.lineColors, size: 4 },
            getFilterValue: { value: buffers.filterValues, size: 1 },
            getRadius: { value: buffers.radii, size: 1 },
            getLineWidth: { value: buffers.lineWidths, size: 1 },
        },
    };
}

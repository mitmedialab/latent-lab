// Legend search — the pure half of "type in the legend's search box and only
// the matching categories stay lit on the map".
//
// The Legend component filters its rows with these predicates and publishes
// the matching keys to useVisualizationSelectionStore.legendSearchKeys; the
// map's colour getters gray out every point whose legend key is not in that
// set (null = no search active, nothing dims). Keeping the row filter and the
// published key set on the same predicates is what guarantees "what you see
// in the list is exactly what stays coloured on the map".

import type { HybridLegendEntry } from '@/components/Visualization/utils/data';

export type LegendSearchKeys = Set<string> | null;

/** Case-insensitive, whitespace-trimmed query; '' means "no search". */
export const normalizeLegendQuery = (query: string): string =>
    query.toLowerCase().trim();

/**
 * A discrete legend row matches when either its raw key or its display label
 * (e.g. "-1" shown as "noise") contains the query. An empty query matches all.
 */
export const legendEntryMatches = (
    normalizedQuery: string,
    key: string | number,
    displayKey?: string
): boolean => {
    if (!normalizedQuery) return true;
    if (String(key).toLowerCase().includes(normalizedQuery)) return true;
    return displayKey != null
        ? displayKey.toLowerCase().includes(normalizedQuery)
        : false;
};

/**
 * Hybrid (multi-dataset) rows: a dataset header matches on the dataset name;
 * a category row matches on its own text OR its parent dataset's name (so
 * searching a dataset keeps every category of that dataset in the list).
 */
export const hybridEntryMatches = (
    normalizedQuery: string,
    entry: HybridLegendEntry,
    datasetName: string
): boolean => {
    if (!normalizedQuery) return true;
    const nameHit = datasetName.toLowerCase().includes(normalizedQuery);
    if (entry.isDatasetHeader) return nameHit;
    return nameHit || entry.category.toLowerCase().includes(normalizedQuery);
};

/**
 * The set of map legend keys a search keeps coloured, or null when there is
 * no active search. Keys are stringified so the map can compare against the
 * (string) legend key it resolves per point.
 *
 * - Single-dataset modes: the surviving discrete rows' keys.
 * - Hybrid mode: the surviving category rows' composite "datasetId:category"
 *   keys (that is the key a point resolves to; headers carry no points).
 */
export const buildLegendSearchKeys = (
    query: string,
    opts: {
        groupByDataset: boolean;
        entries: Iterable<[string | number, unknown]>;
        formatKey?: (key: string) => string;
        hybridEntries?: HybridLegendEntry[];
        datasetName?: (datasetId: number) => string;
    }
): LegendSearchKeys => {
    const q = normalizeLegendQuery(query);
    if (!q) return null;
    const keys = new Set<string>();
    if (opts.groupByDataset) {
        const nameOf = opts.datasetName ?? ((id: number) => String(id));
        for (const entry of opts.hybridEntries ?? []) {
            if (entry.isDatasetHeader) continue;
            if (hybridEntryMatches(q, entry, nameOf(entry.datasetId))) {
                keys.add(`${entry.datasetId}:${entry.category}`);
            }
        }
        return keys;
    }
    Array.from(opts.entries).forEach(([key]) => {
        const keyStr = String(key);
        const display = opts.formatKey ? opts.formatKey(keyStr) : undefined;
        if (legendEntryMatches(q, keyStr, display)) keys.add(keyStr);
    });
    return keys;
};

/**
 * Whether a point whose resolved legend key is `legendKey` falls outside the
 * active legend search (and should therefore render gray). A point with no
 * legend key at all (null) has no row that could match, so it dims too.
 */
export const isOutsideLegendSearch = (
    keys: LegendSearchKeys,
    legendKey: string | number | null | undefined
): boolean => {
    if (keys === null) return false;
    if (legendKey == null) return true;
    return !keys.has(String(legendKey));
};

import { useCallback, useEffect, useMemo } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import api from '@/lib/api';
import {
    MetadataRequirement,
    resolveRequiredFields,
    useMetadataRequirementsStore,
} from '@/stores/useMetadataRequirementsStore';

/**
 * Lazy metadata for the map.
 *
 * One request for the SUMMARY of every field (`/metadata?fields=summary`:
 * name, classification, count/min/max/all_integers, unique values, a value
 * sample — a few KB) and one request per field whose VALUES some consumer
 * registered a need for (`/metadata?field=<name>`, cached for the session).
 * The merged array keeps the full document's shape, so every consumer that
 * read `metadata` before reads it unchanged: a field carries `values` once
 * they are loaded and an empty array (plus `count`) until then. A dataset
 * with a dozen columns and 100k rows used to ship ~35 MB before the
 * colour-by dropdown could list a name; the summary is under 100 KB.
 */

async function fetchFields(path: string, params: Record<string, string>, label: string): Promise<any[]> {
    let result: unknown;
    try {
        result = await api.get<any[]>(path, { params });
    } catch (e: any) {
        throw new Error(
            `${label} request failed (GET ${path}): ` +
                `${e?.status ? `HTTP ${e.status} — ` : ''}${e?.message ?? e}`
        );
    }
    if (!Array.isArray(result)) {
        const preview =
            typeof result === 'string'
                ? `"${(result as string).slice(0, 80).replace(/\s+/g, ' ')}…"`
                : typeof result;
        throw new Error(
            `${label} did not return a JSON array (GET ${path}); got ${preview}. ` +
                `The browser->API request likely hit an HTML/redirect page — verify ` +
                `NEXT_PUBLIC_API_URL and that the proxy routes this path to the app server.`
        );
    }
    return result;
}

export interface MetadataFieldsResult {
    // Summary fields, with `values` filled in for every loaded field.
    metadata: any[];
    // True until the summary has arrived (nothing is known about the fields).
    metadataLoading: boolean;
    // Names whose values were requested but have not arrived yet.
    pendingFields: string[];
    error: Error | null;
}

export function useMetadataFields(slug: string | undefined, initial: any[] = []): MetadataFieldsResult {
    const path = `/dataset/slug/${slug}/metadata`;
    const summaryQuery = useQuery({
        queryKey: ['metadata', slug, 'summary'],
        queryFn: () => fetchFields(path, { fields: 'summary' }, 'Metadata'),
        enabled: !!slug,
        staleTime: 5 * 60 * 1000,
    });
    const summary: any[] | undefined = summaryQuery.data;

    const requirements = useMetadataRequirementsStore((s) => s.requirements);
    const required = useMemo(() => resolveRequiredFields(requirements), [requirements]);
    const fieldNames = useMemo(() => {
        if (!summary) return [] as string[];
        const known = summary.map((f) => f?.name).filter((n): n is string => typeof n === 'string');
        if (required.all) return known;
        const knownSet = new Set(known);
        return required.names.filter((n) => knownSet.has(n));
    }, [summary, required]);

    // Plain objects, not Maps: react-query shares the combined result
    // structurally, so identical results keep their identity across renders
    // and nothing downstream recomputes for no change.
    const combine = useCallback(
        (results: { data?: any[]; isPending: boolean }[]) => {
            const loaded: Record<string, any> = {};
            const pending: string[] = [];
            results.forEach((r, i) => {
                const name = fieldNames[i];
                const field = r.data?.[0];
                if (field && field.name === name) loaded[name] = field;
                else if (r.isPending) pending.push(name);
            });
            return { loaded, pending };
        },
        [fieldNames]
    );
    const { loaded, pending } = useQueries({
        queries: fieldNames.map((name) => ({
            queryKey: ['metadata', slug, 'field', name],
            queryFn: () => fetchFields(path, { field: name }, `Metadata field "${name}"`),
            enabled: !!slug,
            staleTime: Infinity,
        })),
        combine,
    });

    // Merged on the summary and the loaded fields only — never on `initial`,
    // whose identity is the caller's (an inline `[]` would otherwise rebuild
    // this array every render and loop any effect keyed on it).
    const merged = useMemo(() => {
        if (!summary) return null;
        const names = Object.keys(loaded);
        if (names.length === 0) return summary;
        return summary.map((f) =>
            f && Object.prototype.hasOwnProperty.call(loaded, f.name)
                ? { ...f, values: loaded[f.name].values ?? [] }
                : f
        );
    }, [summary, loaded]);
    const metadata = merged ?? initial;

    return {
        metadata,
        metadataLoading: summaryQuery.isPending && !!slug,
        pendingFields: pending,
        error: (summaryQuery.error as Error | null) ?? null,
    };
}

/**
 * Register `names` (or 'all') as needed with values under `key` for as long
 * as the calling component is mounted with that requirement; null clears it.
 */
export function useRequireMetadataFields(key: string, names: MetadataRequirement | null) {
    const setRequirement = useMetadataRequirementsStore((s) => s.setRequirement);
    const signature = names === 'all' ? 'all' : names === null ? null : names.join('\u0000');
    useEffect(() => {
        setRequirement(
            key,
            signature === null ? null : signature === 'all' ? 'all' : signature.split('\u0000').filter(Boolean)
        );
    }, [key, signature, setRequirement]);
    useEffect(() => () => setRequirement(key, null), [key, setRequirement]);
}

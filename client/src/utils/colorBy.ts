/**
 * Default legend colouring (ADR-079).
 *
 * The map opens coloured by a field every viewer sees the same way: the
 * dataset owner's persisted `settings.default_color_by`, else the built-in
 * default. The built-in default is `cluster` on every brand but Algorithmic
 * Mirror, whose handoff opens on the platform colouring (the merge writes
 * each row's platform into `group`, so "group" IS "dot colour = platform").
 *
 * Pure helpers only — the store applies the result, the page resolves it.
 */
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import type { ColorByFieldType } from '@/stores/useVisualizationConfigStore';

/** The colouring a dataset opens on when its owner has not chosen one. */
export const BUILT_IN_COLOR_BY_FIELD: string =
    ACTIVE_BRAND.slug === 'mirror' ? 'group' : 'cluster';

/** The two colourings that need no metadata column. */
export const isBuiltInColorField = (name: string | null | undefined): boolean =>
    name === 'cluster' || name === 'group';

export interface ColorByChoice {
    field: string;
    type: ColorByFieldType;
}

export interface ColorByMetadataField {
    name: string;
    is_numeric?: boolean;
    // Synthetic "Cosine: <concept>" fields the latent-manipulation panel
    // advertises for this session only; never a dataset default.
    _conceptCosine?: boolean;
}

/**
 * Resolve the dataset's persisted default into something the store can
 * apply, against the metadata field list the page already fetched.
 *
 * - unset / '' → the built-in default;
 * - 'cluster' / 'group' → that field, no metadata needed;
 * - a metadata column → the column with its type from the summary
 *   (`is_numeric` → continuous, else discrete);
 * - a column the list does not carry → `null` while the list is still
 *   loading (nothing to decide yet), else the built-in default (the
 *   column was dropped by a reprocess, say — degrade, never break).
 */
export function resolveDefaultColorBy(
    setting: string | null | undefined,
    metadata: ColorByMetadataField[] | null | undefined,
    metadataLoading: boolean
): ColorByChoice | null {
    const name = (setting ?? '').trim();
    if (!name) return { field: BUILT_IN_COLOR_BY_FIELD, type: null };
    if (isBuiltInColorField(name)) return { field: name, type: null };
    const field = (metadata ?? []).find(
        (f) => f && f.name === name && !f._conceptCosine
    );
    if (field) {
        return {
            field: name,
            type: field.is_numeric ? 'continuous' : 'discrete',
        };
    }
    if (metadataLoading) return null;
    return { field: BUILT_IN_COLOR_BY_FIELD, type: null };
}

/**
 * What the owner may pick as the dataset default: the two built-ins
 * (labelled for the brand) and every real metadata column — never the
 * session-only cosine fields.
 */
export function buildDefaultColorByOptions(
    metadata: ColorByMetadataField[] | null | undefined,
    groupLabel: string = ACTIVE_BRAND.slug === 'mirror' ? 'Platform' : 'Group'
): Array<{ value: string; label: string; type: ColorByFieldType }> {
    const options: Array<{
        value: string;
        label: string;
        type: ColorByFieldType;
    }> = [
        { value: 'cluster', label: 'Cluster', type: null },
        { value: 'group', label: groupLabel, type: null },
    ];
    for (const f of metadata ?? []) {
        if (!f || !f.name || f._conceptCosine) continue;
        if (isBuiltInColorField(f.name)) continue;
        options.push({
            value: f.name,
            label: f.name,
            type: f.is_numeric ? 'continuous' : 'discrete',
        });
    }
    return options;
}

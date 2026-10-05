import { create } from 'zustand';

import { BASE_URL } from '@/constants';
import Data from '@/types/Data';
import ClusterLabel from '@/types/ClusterLabel';
import {
    ConceptProjection,
    ConceptVariant,
} from '@/types/ConceptProjection';
import {
    findInterpolationParams,
    interpolateCoordinates,
    crossfadeClusterLabels,
    FadingClusterLabel,
} from '@/components/Visualization/utils/conceptInterpolation';

interface VariantBundle {
    data: Data[];
    clusterLabels: ClusterLabel[];
}

export interface ConceptSimilarityField {
    /** Synthetic Color By field name for this concept's cosine sim, e.g.
     *  "Cosine: law". Doubles as the legend display label. */
    name: string;
    conceptId: number;
    /** Per-object cosine similarity in [-1, 1]. */
    values: { object_id: number; value: number }[];
}

interface LatentManipulationState {
    activeConceptId: number | null;
    /** Slider value in concept-space; clamped to [minK, maxK] of the active concept. */
    kValue: number;
    availableConcepts: ConceptProjection[];
    /** Variants for the *active* concept, sorted ascending by k. */
    variants: ConceptVariant[];
    /** reducer_id → preloaded variant payload. */
    variantData: Map<number, VariantBundle>;
    status: 'idle' | 'loading_concepts' | 'loading_variants' | 'ready' | 'error';
    errorMessage: string | null;
    /** concept_id → cached cosine-similarity field. */
    similarityData: Map<number, ConceptSimilarityField>;
    /** concept_id whose cosine-sim is currently driving Color By, or null. */
    showCosineForConceptId: number | null;
    /** Color By field to restore when the user toggles cosine display off.
     *  null = no saved selection (i.e. no override is active). */
    colorByBeforeCosine: { field: string; type: 'discrete' | 'continuous' | null } | null;
}

interface LatentManipulationActions {
    refreshConcepts: (datasetId: number) => Promise<void>;
    setActiveConcept: (conceptId: number | null, datasetId: number) => Promise<void>;
    setKValue: (k: number) => void;
    deleteConcept: (conceptId: number, datasetId: number) => Promise<void>;
    /** Lazy-load the cosine-similarity field for a concept; idempotent. */
    loadSimilarity: (conceptId: number, datasetId: number) => Promise<ConceptSimilarityField | null>;
    /**
     * Toggle "Show cosine similarity" for a concept. When `conceptId` is
     * non-null, captures the current Color By selection (so we can restore it
     * later), loads the similarity data if needed, and returns the synthetic
     * field name the caller should pass to `setColorByField(name, "continuous")`.
     * When `conceptId` is null, returns the previously-captured Color By so
     * the caller can restore it. The store manages capture/restore bookkeeping.
     */
    setShowCosineFor: (
        conceptId: number | null,
        datasetId: number,
        currentColorBy: { field: string; type: 'discrete' | 'continuous' | null }
    ) => Promise<{ field: string; type: 'discrete' | 'continuous' | null } | null>;
    /** Compute (interpolated coords, faded labels) for the current k. Pure, cheap. */
    getInterpolatedView: () => {
        data: Data[] | null;
        clusterLabels: FadingClusterLabel[];
    };
    /** Reducer id of the variant nearest to the current k (used by hooks that
     *  fetch a single set of labels — they pick the closer side of the bracket
     *  rather than try to crossfade two server payloads). */
    getActiveReducerId: () => number | null;
    reset: () => void;
}

const initialState: LatentManipulationState = {
    activeConceptId: null,
    kValue: 0,
    availableConcepts: [],
    variants: [],
    variantData: new Map(),
    status: 'idle',
    errorMessage: null,
    similarityData: new Map(),
    showCosineForConceptId: null,
    colorByBeforeCosine: null,
};

/** Stable display name used both as the legend Color By option and the
 *  metadata field name. Truncated to keep dropdowns tidy. */
export function cosineFieldNameFor(concept: { id: number; name: string }): string {
    const base = (concept.name || '').trim();
    const trimmed = base.length > 32 ? base.slice(0, 30) + '…' : base;
    return `Cosine: ${trimmed || `concept ${concept.id}`}`;
}

async function fetchVariantBundle(
    datasetId: number,
    reducerId: number
): Promise<VariantBundle> {
    const [dataResp, labelsResp] = await Promise.all([
        fetch(`${BASE_URL}/dataset/${datasetId}/data?reducer_id=${reducerId}`, {
            credentials: 'include',
        }),
        fetch(
            `${BASE_URL}/dataset/${datasetId}/cluster-labels?method=hdbscan&reducer_id=${reducerId}`,
            { credentials: 'include' }
        ),
    ]);
    if (!dataResp.ok) {
        throw new Error(`Failed to load variant data (${dataResp.status})`);
    }
    const data: Data[] = await dataResp.json();
    const clusterLabels: ClusterLabel[] = labelsResp.ok ? await labelsResp.json() : [];
    return { data, clusterLabels };
}

export const useLatentManipulationStore = create<
    LatentManipulationState & LatentManipulationActions
>((set, get) => ({
    ...initialState,

    refreshConcepts: async (datasetId: number) => {
        set({ status: 'loading_concepts', errorMessage: null });
        try {
            const resp = await fetch(`${BASE_URL}/dataset/${datasetId}/concepts`, {
                credentials: 'include',
            });
            if (!resp.ok) throw new Error(`Failed to fetch concepts (${resp.status})`);
            const concepts: ConceptProjection[] = await resp.json();
            set({ availableConcepts: concepts, status: 'ready' });
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : 'unknown error';
            set({ status: 'error', errorMessage: msg });
        }
    },

    setActiveConcept: async (conceptId: number | null, datasetId: number) => {
        if (conceptId === null) {
            set({
                activeConceptId: null,
                variants: [],
                variantData: new Map(),
                kValue: 0,
            });
            return;
        }

        set({ status: 'loading_variants', errorMessage: null, activeConceptId: conceptId });

        try {
            const variantsResp = await fetch(
                `${BASE_URL}/dataset/${datasetId}/concepts/${conceptId}/variants`,
                { credentials: 'include' }
            );
            if (!variantsResp.ok) {
                throw new Error(`Failed to load variants (${variantsResp.status})`);
            }
            const variants: ConceptVariant[] = await variantsResp.json();
            variants.sort((a, b) => a.k - b.k);

            // Preload all variants in parallel.
            const bundles = await Promise.all(
                variants.map((v) => fetchVariantBundle(datasetId, v.reducer_id))
            );
            const variantData = new Map<number, VariantBundle>();
            variants.forEach((v, i) => variantData.set(v.reducer_id, bundles[i]));

            // Default the slider to k=0 if available, otherwise the median k.
            const ks = variants.map((v) => v.k);
            const kZero = ks.includes(0) ? 0 : ks[Math.floor(ks.length / 2)] ?? 0;

            set({
                variants,
                variantData,
                kValue: kZero,
                status: 'ready',
            });
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : 'unknown error';
            set({ status: 'error', errorMessage: msg, activeConceptId: null });
        }
    },

    setKValue: (k: number) => {
        const { variants } = get();
        if (variants.length === 0) {
            set({ kValue: k });
            return;
        }
        const minK = variants[0].k;
        const maxK = variants[variants.length - 1].k;
        set({ kValue: Math.max(minK, Math.min(maxK, k)) });
    },

    deleteConcept: async (conceptId: number, datasetId: number) => {
        try {
            await fetch(`${BASE_URL}/dataset/${datasetId}/concepts/${conceptId}`, {
                method: 'DELETE',
                credentials: 'include',
            });
        } catch (err) {
            // best-effort; refreshConcepts() below resyncs whatever the server says
            console.error('Concept delete failed', err);
        }
        const { activeConceptId, similarityData, showCosineForConceptId } = get();
        if (activeConceptId === conceptId) {
            set({
                activeConceptId: null,
                variants: [],
                variantData: new Map(),
                kValue: 0,
            });
        }
        // Drop any cached similarity for the deleted concept and clear the
        // cosine override if it was the one being shown.
        const newSim = new Map(similarityData);
        newSim.delete(conceptId);
        set({
            similarityData: newSim,
            ...(showCosineForConceptId === conceptId
                ? { showCosineForConceptId: null, colorByBeforeCosine: null }
                : {}),
        });
        await get().refreshConcepts(datasetId);
    },

    loadSimilarity: async (conceptId: number, datasetId: number) => {
        const cached = get().similarityData.get(conceptId);
        if (cached) return cached;

        const concept = get().availableConcepts.find((c) => c.id === conceptId);
        if (!concept) return null;

        try {
            const resp = await fetch(
                `${BASE_URL}/dataset/${datasetId}/concepts/${conceptId}/similarities`,
                { credentials: 'include' }
            );
            if (!resp.ok) {
                throw new Error(`Failed to load similarities (${resp.status})`);
            }
            const rows: { object_id: number; similarity: number }[] = await resp.json();
            const field: ConceptSimilarityField = {
                name: cosineFieldNameFor(concept),
                conceptId,
                values: rows.map((r) => ({ object_id: r.object_id, value: r.similarity })),
            };
            const next = new Map(get().similarityData);
            next.set(conceptId, field);
            set({ similarityData: next });
            return field;
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : 'unknown error';
            set({ status: 'error', errorMessage: msg });
            return null;
        }
    },

    setShowCosineFor: async (
        conceptId: number | null,
        datasetId: number,
        currentColorBy: { field: string; type: 'discrete' | 'continuous' | null }
    ) => {
        // Toggle off → restore captured Color By (if any).
        if (conceptId === null) {
            const restore = get().colorByBeforeCosine;
            set({ showCosineForConceptId: null, colorByBeforeCosine: null });
            return restore;
        }

        // Idempotent: re-toggling the same concept is a no-op.
        if (get().showCosineForConceptId === conceptId) {
            const cached = get().similarityData.get(conceptId);
            return cached
                ? { field: cached.name, type: 'continuous' }
                : null;
        }

        // Capture pre-cosine selection only on the first activation, so that
        // chaining concept A → concept B → off restores the *original* Color By.
        const wasShowingCosine = get().showCosineForConceptId !== null;
        if (!wasShowingCosine) {
            set({ colorByBeforeCosine: currentColorBy });
        }

        const field = await get().loadSimilarity(conceptId, datasetId);
        if (!field) {
            // Loading failed; don't lock the user into a broken state.
            set({ showCosineForConceptId: null });
            return null;
        }

        set({ showCosineForConceptId: conceptId });
        return { field: field.name, type: 'continuous' };
    },

    getInterpolatedView: () => {
        const { variants, variantData, kValue, activeConceptId } = get();
        if (activeConceptId === null || variants.length === 0) {
            return { data: null, clusterLabels: [] };
        }
        const ks = variants.map((v) => v.k);
        const bracket = findInterpolationParams(ks, kValue);
        if (!bracket) return { data: null, clusterLabels: [] };

        const lowVariant = variants[bracket.lowIdx];
        const highVariant = variants[bracket.highIdx];
        const lowBundle = variantData.get(lowVariant.reducer_id);
        const highBundle = variantData.get(highVariant.reducer_id);
        if (!lowBundle || !highBundle) {
            return { data: null, clusterLabels: [] };
        }
        const data =
            lowVariant.reducer_id === highVariant.reducer_id
                ? lowBundle.data
                : interpolateCoordinates(lowBundle.data, highBundle.data, bracket.t);
        const clusterLabels =
            lowVariant.reducer_id === highVariant.reducer_id
                ? lowBundle.clusterLabels.map((l) => ({ ...l, _alpha: 1 }))
                : crossfadeClusterLabels(
                      lowBundle.clusterLabels,
                      highBundle.clusterLabels,
                      bracket.t
                  );
        return { data, clusterLabels };
    },

    getActiveReducerId: () => {
        const { variants, kValue, activeConceptId } = get();
        if (activeConceptId === null || variants.length === 0) return null;
        const ks = variants.map((v) => v.k);
        const bracket = findInterpolationParams(ks, kValue);
        if (!bracket) return null;
        const idx = bracket.t < 0.5 ? bracket.lowIdx : bracket.highIdx;
        return variants[idx]?.reducer_id ?? null;
    },

    reset: () => set({ ...initialState, variantData: new Map() }),
}));

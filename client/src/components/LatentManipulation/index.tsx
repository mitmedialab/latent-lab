import React, { useEffect, useMemo, useState } from 'react';

import { BASE_URL } from '@/constants';
import Dataset from '@/types/Dataset';
import { useLatentManipulationStore } from '@/stores/useLatentManipulationStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { ConceptStatus } from '@/types/ConceptProjection';

interface LatentManipulationProps {
    dataset: Dataset;
}

const STATUS_LABEL: Record<ConceptStatus, string> = {
    pending: 'queued…',
    processing: 'computing…',
    ready: 'ready',
    failed: 'failed',
};

/**
 * Concept Manipulation panel — slot inside ProjectionTransform when displayMode
 * is "Topological Map". Lets the user pick a concept, drag a slider for k, and
 * watch the visualization morph between precomputed AlignedUMAP variants.
 */
const LatentManipulation: React.FC<LatentManipulationProps> = ({ dataset }) => {
    const {
        activeConceptId,
        kValue,
        availableConcepts,
        variants,
        status,
        errorMessage,
        showCosineForConceptId,
        refreshConcepts,
        setActiveConcept,
        setKValue,
        deleteConcept,
        setShowCosineFor,
    } = useLatentManipulationStore();
    const colorByField = useVisualizationConfigStore((s) => s.colorByField);
    const colorByFieldType = useVisualizationConfigStore((s) => s.colorByFieldType);
    const setColorByField = useVisualizationConfigStore((s) => s.setColorByField);

    const handleCosineToggle = async (
        conceptId: number,
        nextChecked: boolean
    ) => {
        if (nextChecked) {
            // Read the *latest* Color By straight from the config store rather
            // than the closure, so a quick re-toggle can't capture a stale
            // "Cosine: …" value as the pre-cosine selection.
            const cur = useVisualizationConfigStore.getState();
            const next = await setShowCosineFor(
                conceptId,
                dataset.id,
                { field: cur.colorByField, type: cur.colorByFieldType }
            );
            if (next) setColorByField(next.field, next.type);
        } else {
            // Critical: read the saved colorByBeforeCosine BEFORE we ask the
            // store to clear it, so we can use it even if the store immediately
            // resets. Order: setColorByField → then clear store state. This
            // prevents any render-cycle effect from observing
            // {showCosineForConceptId: null, colorByField: "Cosine:…"} and
            // doing the wrong thing.
            const saved = useLatentManipulationStore
                .getState()
                .colorByBeforeCosine;
            const target = saved && saved.field
                ? saved
                : { field: 'cluster' as const, type: null as null };
            setColorByField(target.field, target.type);
            await setShowCosineFor(null, dataset.id, {
                field: colorByField,
                type: colorByFieldType,
            });
        }
    };

    const [creating, setCreating] = useState(false);
    const [createError, setCreateError] = useState<string | null>(null);
    const [name, setName] = useState('');
    const [description, setDescription] = useState('');
    const [submitting, setSubmitting] = useState(false);

    useEffect(() => {
        refreshConcepts(dataset.id);
    }, [dataset.id, refreshConcepts]);

    // Light polling so pending concepts visibly transition to ready without
    // requiring the user to refresh manually.
    useEffect(() => {
        const hasPending = availableConcepts.some(
            (c) => c.status === 'pending' || c.status === 'processing'
        );
        if (!hasPending) return;
        const id = setInterval(() => refreshConcepts(dataset.id), 5000);
        return () => clearInterval(id);
    }, [availableConcepts, dataset.id, refreshConcepts]);

    // No auto-revert effect: the checkbox below derives its checked state
    // from the *live* colorByField (not just the store), so if the user picks
    // a different Color By via the legend dropdown the checkbox naturally
    // shows unchecked without us having to write anything back.
    //
    // When the active concept changes (or is deactivated) and the previous
    // concept's cosine is still being shown, restore the saved Color By so
    // the user isn't left with a now-orphaned cosine selection.
    useEffect(() => {
        const saved = useLatentManipulationStore.getState().colorByBeforeCosine;
        if (showCosineForConceptId === null) return;
        if (showCosineForConceptId === activeConceptId) return;
        const target = saved && saved.field
            ? saved
            : { field: 'cluster' as const, type: null as null };
        setColorByField(target.field, target.type);
        setShowCosineFor(null, dataset.id, {
            field: colorByField,
            type: colorByFieldType,
        });
        // We deliberately omit colorByField/colorByFieldType from deps —
        // we want this to fire only when the active concept changes.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [activeConceptId, showCosineForConceptId, dataset.id]);

    const readyConcepts = useMemo(
        () => availableConcepts.filter((c) => c.status === 'ready'),
        [availableConcepts]
    );
    const pendingConcepts = useMemo(
        () => availableConcepts.filter((c) => c.status !== 'ready'),
        [availableConcepts]
    );

    const activeConcept = useMemo(
        () => readyConcepts.find((c) => c.id === activeConceptId) ?? null,
        [readyConcepts, activeConceptId]
    );

    const minK = variants[0]?.k ?? -1;
    const maxK = variants[variants.length - 1]?.k ?? 5;

    const handleCreate = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!name.trim() || !description.trim()) return;
        setSubmitting(true);
        setCreateError(null);
        try {
            const resp = await fetch(`${BASE_URL}/dataset/${dataset.id}/concepts`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: name.trim(),
                    description: description.trim(),
                }),
            });
            if (!resp.ok) {
                const body = await resp.json().catch(() => ({ detail: '' }));
                throw new Error(body.detail || `HTTP ${resp.status}`);
            }
            setName('');
            setDescription('');
            setCreating(false);
            await refreshConcepts(dataset.id);
        } catch (err: unknown) {
            setCreateError(err instanceof Error ? err.message : 'failed');
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div style={{ padding: '8px 4px', display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ fontSize: 12, fontWeight: 600, opacity: 0.85 }}>
                Concept Manipulation
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <label style={{ fontSize: 11, opacity: 0.75 }}>Concept</label>
                <select
                    value={activeConceptId ?? ''}
                    onChange={(e) => {
                        const v = e.target.value;
                        setActiveConcept(v === '' ? null : Number(v), dataset.id);
                    }}
                    style={{ fontSize: 12, padding: '4px 6px' }}
                >
                    <option value="">— None (base view) —</option>
                    {readyConcepts.map((c) => (
                        <option key={c.id} value={c.id}>
                            {c.name}
                        </option>
                    ))}
                </select>
                {activeConcept && (
                    <div style={{ fontSize: 11, opacity: 0.7, marginTop: 2 }}>
                        {activeConcept.description}
                    </div>
                )}
            </div>

            {activeConcept && variants.length > 1 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <label style={{ fontSize: 11, opacity: 0.75 }}>
                        Amplification: k = {kValue.toFixed(2)}
                        {kValue === 0 ? ' (neutral)' : ''}
                    </label>
                    <input
                        type="range"
                        min={minK}
                        max={maxK}
                        step={0.05}
                        value={kValue}
                        onChange={(e) => setKValue(Number(e.target.value))}
                        disabled={status === 'loading_variants'}
                    />
                    <div
                        style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            fontSize: 10,
                            opacity: 0.6,
                        }}
                    >
                        <span>{minK}</span>
                        <span>{maxK}</span>
                    </div>
                    <div style={{ display: 'flex', gap: 6 }}>
                        <button
                            type="button"
                            onClick={() => setKValue(0)}
                            style={{ fontSize: 11, padding: '2px 6px' }}
                        >
                            Reset to 0
                        </button>
                        <button
                            type="button"
                            onClick={() => setActiveConcept(null, dataset.id)}
                            style={{ fontSize: 11, padding: '2px 6px' }}
                        >
                            Deactivate
                        </button>
                    </div>
                    <label
                        style={{
                            fontSize: 11,
                            opacity: 0.85,
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                            cursor: 'pointer',
                            marginTop: 4,
                        }}
                        title="Color points by cosine similarity to this concept's direction. The similarity is computed from each item's original embedding, so colors are stable as you move the slider — what changes is the 2D layout."
                    >
                        <input
                            type="checkbox"
                            // Checkbox is "on" only when the store says we're
                            // showing this concept's cosine AND Color By is
                            // actually pointed at a Cosine field. If either
                            // diverges (e.g. user manually picks Group from
                            // the dropdown), the box self-corrects.
                            checked={
                                showCosineForConceptId === activeConcept.id &&
                                !!colorByField?.startsWith('Cosine: ')
                            }
                            onChange={(e) =>
                                handleCosineToggle(activeConcept.id, e.target.checked)
                            }
                        />
                        Show cosine similarity
                    </label>
                </div>
            )}

            {!creating && (
                <button
                    type="button"
                    onClick={() => setCreating(true)}
                    style={{ fontSize: 12, padding: '4px 8px' }}
                >
                    + Define new concept…
                </button>
            )}

            {creating && (
                <form
                    onSubmit={handleCreate}
                    style={{ display: 'flex', flexDirection: 'column', gap: 4 }}
                >
                    <input
                        type="text"
                        placeholder="Name (e.g. Methodology vs. Substance)"
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        maxLength={120}
                        style={{ fontSize: 12, padding: '4px 6px' }}
                    />
                    <textarea
                        placeholder="One-sentence description of what amplifying this axis would reveal"
                        value={description}
                        onChange={(e) => setDescription(e.target.value)}
                        rows={3}
                        style={{ fontSize: 12, padding: '4px 6px' }}
                    />
                    {createError && (
                        <div style={{ color: '#c62828', fontSize: 11 }}>{createError}</div>
                    )}
                    <div style={{ display: 'flex', gap: 6 }}>
                        <button
                            type="submit"
                            disabled={submitting || !name.trim() || !description.trim()}
                            style={{ fontSize: 12, padding: '4px 8px' }}
                        >
                            {submitting ? 'Submitting…' : 'Create'}
                        </button>
                        <button
                            type="button"
                            onClick={() => {
                                setCreating(false);
                                setCreateError(null);
                            }}
                            style={{ fontSize: 12, padding: '4px 8px' }}
                        >
                            Cancel
                        </button>
                    </div>
                </form>
            )}

            {pendingConcepts.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    <div style={{ fontSize: 11, opacity: 0.75 }}>Pending</div>
                    {pendingConcepts.map((c) => (
                        <div
                            key={c.id}
                            style={{
                                fontSize: 11,
                                opacity: 0.8,
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                gap: 6,
                            }}
                        >
                            <span>
                                {c.name}{' '}
                                <span style={{ opacity: 0.6 }}>· {STATUS_LABEL[c.status]}</span>
                            </span>
                            <button
                                type="button"
                                onClick={() => deleteConcept(c.id, dataset.id)}
                                style={{ fontSize: 10, padding: '0 4px' }}
                                title="Cancel / delete"
                            >
                                ×
                            </button>
                        </div>
                    ))}
                </div>
            )}

            {readyConcepts.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    <div style={{ fontSize: 11, opacity: 0.75 }}>Ready</div>
                    {readyConcepts.map((c) => (
                        <div
                            key={c.id}
                            style={{
                                fontSize: 11,
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                gap: 6,
                            }}
                        >
                            <span>{c.name}</span>
                            <button
                                type="button"
                                onClick={() => deleteConcept(c.id, dataset.id)}
                                style={{ fontSize: 10, padding: '0 4px' }}
                                title="Delete concept"
                            >
                                ×
                            </button>
                        </div>
                    ))}
                </div>
            )}

            {status === 'error' && errorMessage && (
                <div style={{ color: '#c62828', fontSize: 11 }}>{errorMessage}</div>
            )}
        </div>
    );
};

export default LatentManipulation;

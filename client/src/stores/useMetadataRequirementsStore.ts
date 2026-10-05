import { create } from 'zustand';

/**
 * Which metadata fields the map currently needs WITH VALUES.
 *
 * `/metadata` is fetched as a summary (names, classification, stats, a
 * value sample) and a field's full values only when some consumer asks for
 * it: the colour-by / size-by field, the timeline field, the trajectory
 * columns in the sisters view, everything once the list view opens. Each
 * consumer registers under its own key so requirements compose and clear
 * independently; `'all'` from any key loads every field.
 */
export type MetadataRequirement = string[] | 'all';

interface MetadataRequirementsState {
    requirements: Record<string, MetadataRequirement>;
    setRequirement: (key: string, names: MetadataRequirement | null) => void;
    reset: () => void;
}

const sameRequirement = (a: MetadataRequirement | undefined, b: MetadataRequirement) => {
    if (a === undefined) return false;
    if (a === 'all' || b === 'all') return a === b;
    return a.length === b.length && a.every((n, i) => n === b[i]);
};

export const useMetadataRequirementsStore = create<MetadataRequirementsState>((set, get) => ({
    requirements: {},
    setRequirement: (key, names) => {
        const current = get().requirements;
        if (names === null) {
            if (!(key in current)) return;
            const next = { ...current };
            delete next[key];
            set({ requirements: next });
            return;
        }
        const normalized: MetadataRequirement =
            names === 'all' ? 'all' : Array.from(new Set(names.filter(Boolean))).sort();
        if (sameRequirement(current[key], normalized)) return;
        set({ requirements: { ...current, [key]: normalized } });
    },
    reset: () => set({ requirements: {} }),
}));

/** Union of every registered requirement. */
export function resolveRequiredFields(
    requirements: Record<string, MetadataRequirement>
): { all: boolean; names: string[] } {
    const names = new Set<string>();
    let all = false;
    for (const req of Object.values(requirements)) {
        if (req === 'all') all = true;
        else for (const n of req) names.add(n);
    }
    return { all, names: Array.from(names).sort() };
}

/**
 * Multi-select delete on the home screen: the pure half.
 *
 * `HomeApp/index.tsx` owns the React state (a `Set` of selected dataset
 * ids) and the fetches; everything that decides WHICH tiles may be
 * selected, what the header buttons may do, what the confirm says and how a
 * batch runs lives here so it can be unit-tested without mounting the page.
 *
 * Rules:
 *   - Only a dataset the viewer owns can be selected (the server's
 *     `DELETE /dataset/{id}` is owner-only; admins get no bulk override).
 *   - A tile already in 'deleting' is never selectable — its single ×
 *     stays as the retry affordance, as before.
 *   - Busy tiles (pending / processing / updating) ARE selectable: the
 *     single-tile delete already offers stop-and-delete, and the confirm
 *     message says how many of the selection it will interrupt.
 *   - "Select all" acts on the tiles currently SHOWN (after the search
 *     filter); the selection itself survives a search change, so a viewer
 *     can tick across several searches. The confirm therefore lists every
 *     name, visible or not.
 */
import type Dataset from '@/types/Dataset';

export interface Viewer {
    loggedIn: boolean;
    userID?: string | null;
    userEmail?: string | null;
}

export const BUSY_STATUSES: ReadonlySet<string> = new Set([
    'pending',
    'processing',
    'updating',
]);

/** How many names the confirm dialog spells out before "and N more". */
export const CONFIRM_NAME_LIMIT = 10;

export function isOwnedBy(dataset: Dataset, viewer: Viewer): boolean {
    if (!viewer.loggedIn) return false;
    if (viewer.userID != null && dataset.owner_id === viewer.userID)
        return true;
    // TODO: drop the email leg once owner_id is fully migrated (same leg
    // the tile uses to decide `isUserDataset`).
    return viewer.userEmail != null && dataset.email === viewer.userEmail;
}

/** True when the viewer may tick this tile for bulk deletion. */
export function canSelectForDelete(dataset: Dataset, viewer: Viewer): boolean {
    return isOwnedBy(dataset, viewer) && dataset.status !== 'deleting';
}

export function selectableIds(
    datasets: ReadonlyArray<Dataset>,
    viewer: Viewer
): number[] {
    return datasets
        .filter((d) => canSelectForDelete(d, viewer))
        .map((d) => d.id);
}

/**
 * Drop ids that no longer refer to a selectable dataset (deleted on the
 * server, ownership changed, mid-delete, signed out). Returns the SAME set
 * when nothing changed, so callers can hand it to a state setter without
 * causing a re-render.
 */
export function pruneSelection(
    selected: ReadonlySet<number>,
    datasets: ReadonlyArray<Dataset>,
    viewer: Viewer
): ReadonlySet<number> {
    if (selected.size === 0) return selected;
    const allowed = new Set(selectableIds(datasets, viewer));
    let changed = false;
    const next = new Set<number>();
    selected.forEach((id) => {
        if (allowed.has(id)) next.add(id);
        else changed = true;
    });
    return changed ? next : selected;
}

export interface BulkControlInput {
    /** Ids of the selectable tiles currently shown (after the search filter). */
    visibleSelectable: ReadonlyArray<number>;
    selected: ReadonlySet<number>;
    /** A delete (single or bulk) is in flight, or the backend is not up. */
    busy: boolean;
}

export interface BulkControlState {
    canSelectAll: boolean;
    canDeselectAll: boolean;
    canDeleteSelected: boolean;
    /** How many of the shown selectable tiles "Select all" would add. */
    unselectedVisible: number;
}

export function bulkControlState({
    visibleSelectable,
    selected,
    busy,
}: BulkControlInput): BulkControlState {
    const unselectedVisible = visibleSelectable.filter(
        (id) => !selected.has(id)
    ).length;
    return {
        canSelectAll: !busy && unselectedVisible > 0,
        canDeselectAll: !busy && selected.size > 0,
        canDeleteSelected: !busy && selected.size > 0,
        unselectedVisible,
    };
}

export function bulkDeleteConfirmMessage(
    datasets: ReadonlyArray<Dataset>
): string {
    const n = datasets.length;
    const busy = datasets.filter((d) => BUSY_STATUSES.has(d.status)).length;
    const names = datasets
        .slice(0, CONFIRM_NAME_LIMIT)
        .map((d) => `  • ${d.name}`);
    if (n > CONFIRM_NAME_LIMIT) {
        names.push(`  … and ${n - CONFIRM_NAME_LIMIT} more`);
    }
    const lines = [
        `Delete ${n} dataset${n === 1 ? '' : 's'}?`,
        '',
        ...names,
        '',
    ];
    if (busy > 0) {
        lines.push(
            busy === 1
                ? '1 of these is still processing; deleting will stop it and remove all its data.'
                : `${busy} of these are still processing; deleting will stop them and remove all their data.`
        );
    }
    lines.push('This action cannot be undone.');
    return lines.join('\n');
}

export interface BulkDeleteFailure {
    id: number;
    name: string;
    error: string;
}

export interface BulkDeleteOutcome {
    deleted: number[];
    failed: BulkDeleteFailure[];
}

export interface BulkDeleteProgress {
    /** 1-based position of the dataset being deleted. */
    index: number;
    total: number;
    dataset: Dataset;
}

/**
 * Delete datasets one after another. Each delete is the server's own
 * cascade (mark 'deleting' → stop the processing server → drop rows and
 * objects), which is heavy, so the batch is serialised rather than fanned
 * out. A failure is recorded and the batch moves on, so one stuck dataset
 * never blocks the rest.
 */
export async function deleteDatasetsSequentially(
    datasets: ReadonlyArray<Dataset>,
    deleteOne: (dataset: Dataset) => Promise<void>,
    onProgress?: (progress: BulkDeleteProgress) => void
): Promise<BulkDeleteOutcome> {
    const outcome: BulkDeleteOutcome = { deleted: [], failed: [] };
    const total = datasets.length;
    for (let i = 0; i < total; i += 1) {
        const dataset = datasets[i];
        onProgress?.({ index: i + 1, total, dataset });
        try {
            await deleteOne(dataset);
            outcome.deleted.push(dataset.id);
        } catch (error) {
            outcome.failed.push({
                id: dataset.id,
                name: dataset.name,
                error: error instanceof Error ? error.message : 'Unknown error',
            });
        }
    }
    return outcome;
}

export function bulkDeleteFailureMessage(failed: BulkDeleteFailure[]): string {
    const n = failed.length;
    const head = `Failed to delete ${n} dataset${n === 1 ? '' : 's'}:`;
    const body = failed.map((f) => `"${f.name}": ${f.error}`).join('\n');
    return `${head}\n${body}`;
}

import { describe, expect, it, vi } from 'vitest';

import {
    bulkControlState,
    bulkDeleteConfirmMessage,
    bulkDeleteFailureMessage,
    canSelectForDelete,
    CONFIRM_NAME_LIMIT,
    deleteDatasetsSequentially,
    pruneSelection,
    selectableIds,
    type Viewer,
} from '@/components/HomeApp/bulkSelection';
import type Dataset from '@/types/Dataset';

const ME: Viewer = {
    loggedIn: true,
    userID: 'u-me',
    userEmail: 'me@example.org',
};
const ANON: Viewer = {
    loggedIn: false,
    userID: undefined,
    userEmail: undefined,
};

const ds = (over: Partial<Dataset> & { id: number }): Dataset =>
    ({
        name: `Dataset ${over.id}`,
        slug: `dataset-${over.id}`,
        email: 'me@example.org',
        owner_id: 'u-me',
        owner_email: 'me@example.org',
        created_at: '2026-01-01T00:00:00Z',
        description: '',
        public: false,
        status: 'complete',
        data_type: 'sheet',
        ...over,
    }) as Dataset;

describe('canSelectForDelete', () => {
    it('allows an owned dataset in any state but deleting', () => {
        for (const status of [
            'complete',
            'pending',
            'processing',
            'updating',
            'error',
            'failed',
        ]) {
            expect(canSelectForDelete(ds({ id: 1, status }), ME)).toBe(true);
        }
        expect(canSelectForDelete(ds({ id: 1, status: 'deleting' }), ME)).toBe(
            false
        );
    });

    it("refuses another user's dataset, public or not", () => {
        expect(
            canSelectForDelete(
                ds({ id: 1, owner_id: 'u-other', email: 'o@x' }),
                ME
            )
        ).toBe(false);
        expect(
            canSelectForDelete(
                ds({ id: 1, owner_id: 'u-other', email: 'o@x', public: true }),
                ME
            )
        ).toBe(false);
    });

    it('falls back to the legacy email leg when owner_id does not match', () => {
        expect(canSelectForDelete(ds({ id: 1, owner_id: 'legacy' }), ME)).toBe(
            true
        );
    });

    it('refuses everything for an anonymous viewer', () => {
        expect(canSelectForDelete(ds({ id: 1 }), ANON)).toBe(false);
        expect(selectableIds([ds({ id: 1 }), ds({ id: 2 })], ANON)).toEqual([]);
    });
});

describe('pruneSelection', () => {
    const list = [
        ds({ id: 1 }),
        ds({ id: 2, status: 'deleting' }),
        ds({ id: 3, owner_id: 'x', email: 'x' }),
    ];

    it('returns the same set when every id is still selectable', () => {
        const sel = new Set([1]);
        expect(pruneSelection(sel, list, ME)).toBe(sel);
        const empty = new Set<number>();
        expect(pruneSelection(empty, list, ME)).toBe(empty);
    });

    it('drops ids that vanished, went mid-delete or are not owned', () => {
        const sel = new Set([1, 2, 3, 99]);
        const next = pruneSelection(sel, list, ME);
        expect(next).not.toBe(sel);
        expect(Array.from(next)).toEqual([1]);
    });

    it('empties the selection when the viewer signs out', () => {
        expect(Array.from(pruneSelection(new Set([1]), list, ANON))).toEqual(
            []
        );
    });
});

describe('bulkControlState', () => {
    it('with nothing selected: only Select all is enabled', () => {
        const s = bulkControlState({
            visibleSelectable: [1, 2],
            selected: new Set(),
            busy: false,
        });
        expect(s).toEqual({
            canSelectAll: true,
            canDeselectAll: false,
            canDeleteSelected: false,
            unselectedVisible: 2,
        });
    });

    it('with every shown tile selected: Select all is disabled, the others enabled', () => {
        const s = bulkControlState({
            visibleSelectable: [1, 2],
            selected: new Set([1, 2]),
            busy: false,
        });
        expect(s.canSelectAll).toBe(false);
        expect(s.canDeselectAll).toBe(true);
        expect(s.canDeleteSelected).toBe(true);
        expect(s.unselectedVisible).toBe(0);
    });

    it('a selection hidden by the search filter still enables Deselect / Delete', () => {
        const s = bulkControlState({
            visibleSelectable: [],
            selected: new Set([7]),
            busy: false,
        });
        expect(s.canSelectAll).toBe(false);
        expect(s.canDeselectAll).toBe(true);
        expect(s.canDeleteSelected).toBe(true);
    });

    it('nothing selectable shown and nothing selected: everything disabled', () => {
        const s = bulkControlState({
            visibleSelectable: [],
            selected: new Set(),
            busy: false,
        });
        expect(s.canSelectAll).toBe(false);
        expect(s.canDeselectAll).toBe(false);
        expect(s.canDeleteSelected).toBe(false);
    });

    it('busy (delete in flight / backend down) disables all three', () => {
        const s = bulkControlState({
            visibleSelectable: [1],
            selected: new Set([2]),
            busy: true,
        });
        expect(s.canSelectAll).toBe(false);
        expect(s.canDeselectAll).toBe(false);
        expect(s.canDeleteSelected).toBe(false);
    });
});

describe('bulkDeleteConfirmMessage', () => {
    it('names every dataset and says it cannot be undone', () => {
        const msg = bulkDeleteConfirmMessage([
            ds({ id: 1, name: 'Alpha' }),
            ds({ id: 2, name: 'Beta' }),
        ]);
        expect(msg).toContain('Delete 2 datasets?');
        expect(msg).toContain('• Alpha');
        expect(msg).toContain('• Beta');
        expect(msg).toContain('cannot be undone');
        expect(msg).not.toContain('still processing');
    });

    it('uses the singular for one dataset', () => {
        expect(bulkDeleteConfirmMessage([ds({ id: 1 })])).toContain(
            'Delete 1 dataset?'
        );
    });

    it('warns how many of the selection are still processing', () => {
        const one = bulkDeleteConfirmMessage([
            ds({ id: 1, status: 'processing' }),
            ds({ id: 2 }),
        ]);
        expect(one).toContain('1 of these is still processing');
        const two = bulkDeleteConfirmMessage([
            ds({ id: 1, status: 'pending' }),
            ds({ id: 2, status: 'updating' }),
            ds({ id: 3 }),
        ]);
        expect(two).toContain('2 of these are still processing');
    });

    it('truncates a long list after CONFIRM_NAME_LIMIT names', () => {
        const many = Array.from({ length: CONFIRM_NAME_LIMIT + 3 }, (_, i) =>
            ds({ id: i + 1, name: `Name ${i + 1}` })
        );
        const msg = bulkDeleteConfirmMessage(many);
        expect(msg).toContain(`Delete ${CONFIRM_NAME_LIMIT + 3} datasets?`);
        expect(msg).toContain(`• Name ${CONFIRM_NAME_LIMIT}`);
        expect(msg).not.toContain(`• Name ${CONFIRM_NAME_LIMIT + 1}`);
        expect(msg).toContain('and 3 more');
    });
});

describe('deleteDatasetsSequentially', () => {
    it('deletes one at a time, in order, reporting progress', async () => {
        const order: number[] = [];
        let inFlight = 0;
        let maxInFlight = 0;
        const deleteOne = vi.fn(async (d: Dataset) => {
            inFlight += 1;
            maxInFlight = Math.max(maxInFlight, inFlight);
            await new Promise((r) => setTimeout(r, 1));
            order.push(d.id);
            inFlight -= 1;
        });
        const progress: Array<[number, number, number]> = [];
        const outcome = await deleteDatasetsSequentially(
            [ds({ id: 3 }), ds({ id: 1 }), ds({ id: 2 })],
            deleteOne,
            (p) => progress.push([p.index, p.total, p.dataset.id])
        );
        expect(order).toEqual([3, 1, 2]);
        expect(maxInFlight).toBe(1);
        expect(progress).toEqual([
            [1, 3, 3],
            [2, 3, 1],
            [3, 3, 2],
        ]);
        expect(outcome).toEqual({ deleted: [3, 1, 2], failed: [] });
    });

    it('records a failure and carries on with the rest', async () => {
        const deleteOne = vi.fn(async (d: Dataset) => {
            if (d.id === 2) throw new Error('HTTP 500: boom');
        });
        const outcome = await deleteDatasetsSequentially(
            [ds({ id: 1 }), ds({ id: 2, name: 'Broken' }), ds({ id: 3 })],
            deleteOne
        );
        expect(deleteOne).toHaveBeenCalledTimes(3);
        expect(outcome.deleted).toEqual([1, 3]);
        expect(outcome.failed).toEqual([
            { id: 2, name: 'Broken', error: 'HTTP 500: boom' },
        ]);
        expect(bulkDeleteFailureMessage(outcome.failed)).toBe(
            'Failed to delete 1 dataset:\n"Broken": HTTP 500: boom'
        );
    });

    it('turns a non-Error rejection into "Unknown error"', async () => {
        const outcome = await deleteDatasetsSequentially(
            [ds({ id: 1 })],
            async () => {
                throw 'nope';
            }
        );
        expect(outcome.failed[0].error).toBe('Unknown error');
    });

    it('does nothing for an empty batch', async () => {
        const deleteOne = vi.fn();
        expect(await deleteDatasetsSequentially([], deleteOne)).toEqual({
            deleted: [],
            failed: [],
        });
        expect(deleteOne).not.toHaveBeenCalled();
    });
});

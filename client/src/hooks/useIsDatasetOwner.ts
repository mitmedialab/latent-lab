'use client';

import { useSession } from 'next-auth/react';

import Dataset from '@/types/Dataset';

export interface DatasetOwnership {
    // True only for an authenticated session whose user id matches the
    // dataset's owner_id (compared as strings — the session id is a string,
    // the dataset record's owner_id may arrive as a number on some paths).
    isOwner: boolean;
    isAuthenticated: boolean;
}

/**
 * Resolve whether the current viewer owns `dataset` (ADR-075).
 *
 * Mirrors the ownership check HomeApp does when filtering tiles: the
 * NextAuth session's `user.id` against `dataset.owner_id`. Anonymous
 * viewers of public datasets, and signed-in non-owners, both get
 * `isOwner: false` — they can still switch the timeline field, but the
 * choice stays session-only instead of being persisted on the dataset.
 */
export function useIsDatasetOwner(
    dataset?: Pick<Dataset, 'owner_id'> | null
): DatasetOwnership {
    const { data: session, status } = useSession();
    const isAuthenticated = status === 'authenticated';
    const userId = session?.user?.id;
    const ownerId = dataset?.owner_id;
    const isOwner =
        isAuthenticated &&
        userId !== undefined &&
        userId !== null &&
        ownerId !== undefined &&
        ownerId !== null &&
        String(userId) === String(ownerId);
    return { isOwner, isAuthenticated };
}

export default useIsDatasetOwner;

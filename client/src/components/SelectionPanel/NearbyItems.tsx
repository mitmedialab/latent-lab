'use client';

import { useEffect, useState } from 'react';

import api from '@/lib/api';
import styles from './NearbyItems.module.css';

/**
 * "Nearby" — the k nearest items to the selected one, by cosine over its
 * stored document vector (ADR-074). Backed by
 * GET /v2/dataset/{id}/items/{wireId}/neighbors, which exists only for
 * datasets on the v2 engine; callers must not render this for legacy
 * datasets, where it would be a dead end.
 */

export interface NearbyItem {
    id: number;
    title: string | null;
    link: string | null;
    score: number;
    x: number | null;
    y: number | null;
}

interface NearbyItemsProps {
    datasetId: number;
    /** Wire id of the selected item. */
    itemId: number;
    k?: number;
    /** Select a neighbour on the map (same path as clicking its point). */
    onSelect?: (id: number) => void;
}

export default function NearbyItems({ datasetId, itemId, k = 6, onSelect }: NearbyItemsProps) {
    const [items, setItems] = useState<NearbyItem[] | null>(null);

    useEffect(() => {
        let cancelled = false;
        setItems(null);
        api.get<{ results: NearbyItem[] }>(
            `/v2/dataset/${datasetId}/items/${itemId}/neighbors?k=${k}`,
        )
            .then((res) => {
                if (!cancelled) setItems(res?.results ?? []);
            })
            .catch(() => {
                if (!cancelled) setItems([]);
            });
        return () => {
            cancelled = true;
        };
    }, [datasetId, itemId, k]);

    // Empty while the item is still being embedded — say nothing rather
    // than show an empty box with a heading.
    if (!items || items.length === 0) return null;

    return (
        <div className={styles.nearby} data-nearby-items>
            <div className={styles.nearbyTitle}>Nearby</div>
            <ul className={styles.nearbyList}>
                {items.map((item) => (
                    <li key={item.id} className={styles.nearbyRow}>
                        <button
                            type="button"
                            className={styles.nearbyButton}
                            onClick={() => onSelect?.(item.id)}
                            title={item.title ?? undefined}
                        >
                            <span className={styles.nearbyLabel}>
                                {item.title || 'Untitled'}
                            </span>
                            {/* Distance = 1 − cosine similarity, as in the handoff */}
                            <span className={styles.nearbyDistance}>
                                {(1 - item.score).toFixed(2)}
                            </span>
                        </button>
                    </li>
                ))}
            </ul>
        </div>
    );
}

import { useEffect, useMemo, useRef, useState } from 'react';

import type FormattedData from '../types/FormattedData';
import {
    CardFrame,
    MailCardData,
    drawMailCard,
    layoutCards,
    pickCardPoints,
} from '../utils/mailCards';

/**
 * Cards for the messages in view (ADR-082 addendum; utils/mailCards.ts has
 * the why). While `enabled`, the hook asks the server for what a card shows
 * for the points handed in (one small request, only for the ones it has not
 * seen), paints them into ONE canvas and returns it with the icon mapping
 * for an IconLayer. Nothing is built ahead of time and nothing is stored:
 * the texture holds only the current set, and the card text is kept for the
 * last `DATA_CACHE_MAX` messages so panning back is instant.
 */

export interface MailCardAtlas {
    /** A fresh canvas per repaint, so deck.gl sees a new texture source. */
    image: HTMLCanvasElement;
    mapping: Record<string, CardFrame>;
    /** The points that have a card in `image`. */
    points: FormattedData[];
    ids: ReadonlySet<number>;
}

interface Args {
    enabled: boolean;
    datasetId: number | undefined;
    baseUrl: string;
    /** The viewport-culled points (the title layer's set). */
    points: readonly FormattedData[];
    centreX: number;
    centreY: number;
    /** The colour the map gives a point (its cluster, by default). */
    colorOf: (point: FormattedData) => readonly number[];
}

const DATA_CACHE_MAX = 2000;
/** Wait for the camera to settle before fetching and repainting. */
const SETTLE_MS = 140;
const NO_POINTS: readonly FormattedData[] = [];

export async function fetchMailCards(
    baseUrl: string,
    datasetId: number,
    ids: number[],
    signal?: AbortSignal
): Promise<MailCardData[]> {
    const response = await fetch(`${baseUrl}/dataset/${datasetId}/item-cards`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
        signal,
    });
    if (!response.ok) return [];
    const body = await response.json();
    return Array.isArray(body) ? body : [];
}

export function useMailCards({
    enabled,
    datasetId,
    baseUrl,
    points,
    centreX,
    centreY,
    colorOf,
}: Args): MailCardAtlas | null {
    const [atlas, setAtlas] = useState<MailCardAtlas | null>(null);
    const cache = useRef(new Map<number, MailCardData>());
    const cacheDataset = useRef<number | undefined>(undefined);

    const wanted = useMemo(
        () => (enabled ? pickCardPoints(points, centreX, centreY) : NO_POINTS),
        [enabled, points, centreX, centreY]
    );
    // The set, not the order: a pan that keeps the same messages in view
    // repaints nothing.
    const signature = useMemo(
        () =>
            wanted
                .map((p) => p.id)
                .sort((a, b) => a - b)
                .join(','),
        [wanted]
    );
    const wantedRef = useRef(wanted);
    wantedRef.current = wanted;

    useEffect(() => {
        if (!enabled || datasetId == null || signature === '') {
            setAtlas(null);
            return;
        }
        if (cacheDataset.current !== datasetId) {
            cache.current.clear();
            cacheDataset.current = datasetId;
        }
        const controller = new AbortController();
        const timer = setTimeout(async () => {
            const current = wantedRef.current;
            const known = cache.current;
            const missing = current.filter((p) => !known.has(p.id)).map((p) => p.id);
            if (missing.length) {
                try {
                    const cards = await fetchMailCards(baseUrl, datasetId, missing, controller.signal);
                    for (const card of cards) {
                        known.delete(card.id);
                        known.set(card.id, card);
                    }
                    while (known.size > DATA_CACHE_MAX) {
                        known.delete(known.keys().next().value as number);
                    }
                } catch {
                    // Aborted or offline: paint what is already known.
                }
            }
            if (controller.signal.aborted) return;

            const carded = current.filter((p) => known.has(p.id));
            if (carded.length === 0) {
                setAtlas(null);
                return;
            }
            const { mapping, width, height } = layoutCards(carded.map((p) => p.id));
            const canvas = document.createElement('canvas');
            canvas.width = width;
            canvas.height = height;
            const ctx = canvas.getContext('2d');
            if (!ctx) return;
            const now = new Date();
            const drawn: FormattedData[] = [];
            for (const point of carded) {
                const frame = mapping[String(point.id)];
                if (!frame) continue;
                drawMailCard(ctx, frame.x, frame.y, known.get(point.id)!, colorOf(point), now);
                drawn.push(point);
            }
            setAtlas({
                image: canvas,
                mapping,
                points: drawn,
                ids: new Set(drawn.map((p) => p.id)),
            });
        }, SETTLE_MS);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    }, [enabled, datasetId, baseUrl, signature, colorOf]);

    return enabled ? atlas : null;
}

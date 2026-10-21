import { useEffect, useState } from 'react';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';

/**
 * The dataset's thumbnail atlas, as `GET /dataset/{slug}/atlas` serves it.
 *
 * A v2 dataset builds its tiles AFTER its row is marked complete (the
 * `thumbnails_v2` job is not a finalize dependency), so the one-shot fetch
 * the map used to do on open found nothing and the user saw no thumbnails in
 * either mode until a reload — if they ever reloaded. The server now says
 * `pending` while that job is queued or running, and this hook keeps asking
 * with a gentle backoff until the atlas lands (or `ATLAS_POLL_MAX_MS` passes),
 * applying only responses that actually changed so deck.gl's textures are not
 * reloaded for nothing. The loading veil (`atlasLoading`) covers the first
 * request only, exactly as before; polls happen behind the live map.
 */

export interface AtlasRecord {
    url: string;
    width: number;
    height: number;
    index: number;
}

export interface AtlasState {
    /** Atlas textures in index order; URLs carry a cache-buster. */
    atlases: AtlasRecord[];
    /** `atlas_<i>` → `<id>.png` → fractional rect, as the server packs it. */
    metadata: Record<string, any>;
    /** Per-atlas texture size (indexed by atlas number). */
    widths: number[];
    heights: number[];
    /** True while the server says the atlas is still being built (v2). */
    pending: boolean;
}

export const EMPTY_ATLAS_STATE: AtlasState = Object.freeze({
    atlases: [],
    metadata: {},
    widths: [2048],
    heights: [2048],
    pending: false,
}) as AtlasState;

/** Delay before the next request while pending: 3 s → … → 30 s, then 30 s. */
export const ATLAS_POLL_DELAYS_MS = [3_000, 5_000, 8_000, 13_000, 21_000, 30_000] as const;
/** Stop polling after this long; a job still not done by then is stuck or
 *  very slow, and the next open of the dataset picks its atlas up. */
export const ATLAS_POLL_MAX_MS = 20 * 60 * 1000;

export function atlasPollDelay(attempt: number): number {
    const i = Math.max(0, Math.min(attempt, ATLAS_POLL_DELAYS_MS.length - 1));
    return ATLAS_POLL_DELAYS_MS[i];
}

export function shouldKeepPolling(pending: unknown, elapsedMs: number): boolean {
    return pending === true && elapsedMs < ATLAS_POLL_MAX_MS;
}

/**
 * Cheap identity of a response — atlas count plus tile count — so a poll that
 * returns the same atlas does not churn state (and deck.gl's textures).
 */
export function atlasSignature(data: unknown): string {
    const body = (data ?? {}) as { atlases?: unknown; metadata?: unknown };
    const atlases = Array.isArray(body.atlases) ? body.atlases.length : 0;
    let tiles = 0;
    const metadata = body.metadata;
    if (metadata && typeof metadata === 'object') {
        for (const entries of Object.values(metadata as Record<string, unknown>)) {
            if (entries && typeof entries === 'object') tiles += Object.keys(entries).length;
        }
    }
    return `${atlases}|${tiles}`;
}

/** The hook's state for one server response (`cacheBuster` is appended to
 *  every atlas URL so a repacked atlas is never served from the image cache). */
export function parseAtlasResponse(data: unknown, cacheBuster: string): AtlasState {
    const body = (data ?? {}) as { atlases?: AtlasRecord[]; metadata?: Record<string, any>; pending?: unknown };
    const list = Array.isArray(body.atlases) ? body.atlases : [];
    const pending = body.pending === true;
    if (list.length === 0) {
        return pending ? { ...EMPTY_ATLAS_STATE, pending } : EMPTY_ATLAS_STATE;
    }
    return {
        atlases: list.map((a) => ({ ...a, url: `${a.url}${cacheBuster}` })),
        metadata: body.metadata || {},
        widths: list.map((a) => a.width || 2048),
        heights: list.map((a) => a.height || 2048),
        pending,
    };
}

export function useAtlas(slug: string | undefined, baseUrl: string, atlasVersion: number): AtlasState {
    const [state, setState] = useState<AtlasState>(EMPTY_ATLAS_STATE);
    const setAtlasLoading = useLoadingStateStore((s) => s.setAtlasLoading);

    useEffect(() => {
        if (!slug) return undefined;
        let cancelled = false;
        let timer: ReturnType<typeof setTimeout> | null = null;
        let applied: string | null = null;
        const startedAt = Date.now();

        const request = async (attempt: number) => {
            const first = attempt === 0;
            if (first) setAtlasLoading(true);
            const cacheBuster = `?v=${atlasVersion}&t=${Date.now()}`;
            try {
                const response = await fetch(`${baseUrl}/dataset/${slug}/atlas${cacheBuster}`, {
                    credentials: 'include',
                });
                if (cancelled) return;
                if (!response.ok) {
                    console.warn(`Atlas API returned ${response.status}: ${response.statusText}`);
                    setState(EMPTY_ATLAS_STATE);
                    return;
                }
                const data = await response.json();
                if (cancelled) return;
                const pending = (data as { pending?: unknown } | null)?.pending === true;
                const signature = `${atlasSignature(data)}|${pending}`;
                if (signature !== applied) {
                    applied = signature;
                    setState(parseAtlasResponse(data, cacheBuster));
                }
                if (shouldKeepPolling(pending, Date.now() - startedAt)) {
                    timer = setTimeout(() => {
                        timer = null;
                        void request(attempt + 1);
                    }, atlasPollDelay(attempt));
                }
            } catch (error) {
                if (cancelled) return;
                console.error('Error fetching atlas data:', error);
                setState(EMPTY_ATLAS_STATE);
            } finally {
                if (first) setAtlasLoading(false);
            }
        };

        void request(0);
        return () => {
            cancelled = true;
            if (timer) clearTimeout(timer);
        };
    }, [slug, baseUrl, atlasVersion, setAtlasLoading]);

    return state;
}

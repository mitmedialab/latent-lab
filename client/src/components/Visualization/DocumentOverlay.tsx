import React, { useState, useEffect, useRef, useCallback } from 'react';
import { DeckGLRef } from '@deck.gl/react';
import { LinearInterpolator } from '@deck.gl/core';
import { BASE_URL } from '@/constants';
import FormattedData from './types/FormattedData';
import ViewState from './types/ViewState';

interface DocumentOverlayProps {
    deckRef: React.RefObject<DeckGLRef>;
    formattedData: FormattedData[];
    viewState: ViewState;
    setViewState: (vs: ViewState | ((prev: ViewState) => ViewState)) => void;
    /** Current thumbnail pixel size (sizeScale * zoomGrowth already applied) */
    currentThumbnailSize: number;
    snapPositions: Map<number, [number, number]> | null;
    active: boolean;
    iconMapping: Record<string, any> | null;
    /** Called when the focused item changes so thumbnail layer can hide it */
    onFocusedItemChange: (id: number | null) => void;
}

interface CachedDoc {
    link: string;
    image: string;
    title: string;
    contentUrl: string; // resolved full-res content URL
    isPdf: boolean;
    datasetId: number;
}

// Session-level cache so reloads are instant
const docCache = new Map<number, CachedDoc>();

const DocumentOverlay: React.FC<DocumentOverlayProps> = ({
    deckRef,
    formattedData,
    viewState,
    setViewState,
    currentThumbnailSize,
    snapPositions,
    active,
    iconMapping,
    onFocusedItemChange,
}) => {
    const [focusedId, setFocusedId] = useState<number | null>(null);
    const [doc, setDoc] = useState<CachedDoc | null>(null);
    const [loading, setLoading] = useState(false);
    const [contentError, setContentError] = useState(false);
    const prevActiveRef = useRef(false);

    const findClosestToCenter = useCallback((): FormattedData | null => {
        const deck = deckRef.current?.deck;
        if (!deck || formattedData.length === 0) return null;
        const viewports = deck.getViewports();
        if (!viewports || viewports.length === 0) return null;
        const vp = viewports[0];
        const screenCx = window.innerWidth / 2;
        const screenCy = window.innerHeight / 2;
        let closest: FormattedData | null = null;
        let minDist = Infinity;
        for (const d of formattedData) {
            const wx = snapPositions?.get(d.id)?.[0] ?? d.x;
            const wy = snapPositions?.get(d.id)?.[1] ?? d.y;
            const [sx, sy] = vp.project([wx, wy]);
            const dist = (sx - screenCx) ** 2 + (sy - screenCy) ** 2;
            if (dist < minDist) { minDist = dist; closest = d; }
        }
        return closest;
    }, [deckRef, formattedData, snapPositions]);

    // When active transitions false→true, find closest item and center
    // Also retry if active is true but focusedId is null (viewport wasn't ready)
    useEffect(() => {
        if (active && (focusedId === null || !prevActiveRef.current)) {
            const item = findClosestToCenter();
            if (item) {
                const wx = snapPositions?.get(item.id)?.[0] ?? item.x;
                const wy = snapPositions?.get(item.id)?.[1] ?? item.y;

                setFocusedId(item.id);
                onFocusedItemChange(item.id);

                setViewState((prev: ViewState) => ({
                    ...prev,
                    target: [wx, wy, 0],
                    transitionDuration: 500,
                    transitionInterpolator: new LinearInterpolator(['target']),
                }));

                if (docCache.has(item.id)) {
                    setDoc(docCache.get(item.id)!);
                    setLoading(false);
                } else {
                    setLoading(true);
                    setDoc(null);
                    fetch(`${BASE_URL}/object/${item.id}`, { credentials: 'include' })
                        .then((res) => res.json())
                        .then((data) => {
                            const datasetId = data.datasetId || data.dataset_id || 0;
                            const title = data.title || '';
                            const link = data.link || '';
                            const image = data.image || data.thumbnail_url || '';

                            // Resolve full-res content URL:
                            // 1. Use the new content endpoint for storage-backed files
                            // 2. Fall back to external link if available
                            // 3. Last resort: thumbnail image
                            let contentUrl = `${BASE_URL}/dataset/${datasetId}/content/${item.id}`;
                            let isPdf = title.toLowerCase().endsWith('.pdf') ||
                                        link.toLowerCase().endsWith('.pdf');

                            const cached: CachedDoc = {
                                link, image, title, contentUrl, isPdf, datasetId,
                            };
                            docCache.set(item.id, cached);
                            setDoc(cached);
                            setLoading(false);
                        })
                        .catch(() => setLoading(false));
                }
            }
        }
        if (!active && prevActiveRef.current) {
            setFocusedId(null);
            setDoc(null);
            setContentError(false);
            onFocusedItemChange(null);
        }
        prevActiveRef.current = active;
    }, [active, focusedId]);

    if (!active || focusedId === null) return null;

    const deck = deckRef.current?.deck;
    if (!deck) return null;
    const viewports = deck.getViewports();
    if (!viewports || viewports.length === 0) return null;
    const vp = viewports[0];

    const focusedItem = formattedData.find((d) => d.id === focusedId);
    if (!focusedItem) return null;

    const wx = snapPositions?.get(focusedId)?.[0] ?? focusedItem.x;
    const wy = snapPositions?.get(focusedId)?.[1] ?? focusedItem.y;
    const [screenX, screenY] = vp.project([wx, wy]);

    // Match the exact thumbnail dimensions on screen
    // IconLayer with sizeScale=S renders icons at S pixels wide
    let renderW = currentThumbnailSize;
    let renderH = currentThumbnailSize;
    if (iconMapping) {
        const key = `${focusedId}.png`;
        const meta = iconMapping[key];
        if (meta?.original_width && meta?.original_height) {
            const aspect = meta.original_height / meta.original_width;
            if (aspect > 1) {
                // Taller than wide: width stays S, height = S * aspect
                renderH = currentThumbnailSize * aspect;
            } else {
                // Wider than tall: height = S * aspect
                renderH = currentThumbnailSize * aspect;
            }
        }
    }

    const isPdf = doc?.isPdf || false;

    // Primary: full-res content endpoint; fallback: image/thumbnail URL
    const primaryUrl = doc?.contentUrl || '';
    const fallbackUrl = doc?.image
        ? (doc.image.startsWith('/') ? `${BASE_URL}${doc.image}` : doc.image)
        : '';
    const displayUrl = contentError ? fallbackUrl : primaryUrl;

    return (
        <div
            style={{
                position: 'fixed',
                top: 0,
                left: 0,
                width: '100vw',
                height: '100vh',
                pointerEvents: 'none',
                zIndex: 12,
            }}
        >
            <div
                style={{
                    position: 'absolute',
                    left: screenX - renderW / 2,
                    top: screenY - renderH / 2,
                    width: renderW,
                    height: renderH,
                    pointerEvents: 'auto',
                    overflow: 'hidden',
                    borderRadius: Math.min(currentThumbnailSize * 0.08, 24),
                    backgroundColor: '#fff',
                }}
            >
                {loading ? (
                    <div
                        style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            width: '100%',
                            height: '100%',
                            backgroundColor: 'rgba(0,0,0,0.4)',
                        }}
                    >
                        <div
                            style={{
                                width: Math.min(48, renderW * 0.1),
                                height: Math.min(48, renderW * 0.1),
                                border: '3px solid rgba(255,255,255,0.3)',
                                borderTopColor: '#fff',
                                borderRadius: '50%',
                                animation: 'doc-overlay-spin 0.8s linear infinite',
                            }}
                        />
                    </div>
                ) : isPdf && displayUrl ? (
                    <iframe
                        src={displayUrl}
                        style={{
                            width: '100%',
                            height: '100%',
                            border: 'none',
                            backgroundColor: '#fff',
                        }}
                        title={doc?.title}
                    />
                ) : displayUrl ? (
                    <img
                        src={displayUrl}
                        alt={doc?.title}
                        style={{
                            width: '100%',
                            height: '100%',
                            objectFit: 'cover',
                        }}
                        onError={() => {
                            // If primary content endpoint fails, fall back to thumbnail
                            if (!contentError) {
                                setContentError(true);
                            }
                        }}
                    />
                ) : null}
            </div>

            <style>{`
                @keyframes doc-overlay-spin {
                    to { transform: rotate(360deg); }
                }
            `}</style>
        </div>
    );
};

export default DocumentOverlay;

import React, { useCallback, useEffect, useState } from 'react';
import { DeckGLRef } from '@deck.gl/react';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useThemeStore } from '@/stores/useThemeStore';

interface SelectionConnectorProps {
    deckRef: React.RefObject<DeckGLRef | null>;
    selectedPointWorldPos: { x: number; y: number } | null;
    viewState: unknown; // dependency trigger for re-projection on pan/zoom
}

const SelectionConnector = ({
    deckRef,
    selectedPointWorldPos,
    viewState,
}: SelectionConnectorProps) => {
    const { selectionPanelOpen } = useUIPanelStore();
    const theme = useThemeStore((s) => s.theme);
    const [line, setLine] = useState<{
        x1: number;
        y1: number;
        x2: number;
        y2: number;
    } | null>(null);

    const updateLine = useCallback(() => {
        if (!selectedPointWorldPos || !selectionPanelOpen) {
            setLine(null);
            return;
        }

        const deck = deckRef.current?.deck;
        if (!deck) {
            setLine(null);
            return;
        }

        const viewport = (deck as any).getViewports?.()[0];
        if (!viewport) {
            setLine(null);
            return;
        }

        const [screenX, screenY] = viewport.project([
            selectedPointWorldPos.x,
            selectedPointWorldPos.y,
        ]);

        // Find the SelectionPanel DOM element
        const panelEl = document.querySelector(
            '[data-selection-panel]'
        ) as HTMLElement | null;
        if (!panelEl) {
            setLine(null);
            return;
        }

        const rect = panelEl.getBoundingClientRect();

        setLine({
            x1: screenX,
            y1: screenY,
            x2: rect.left,
            y2: rect.top + 20,
        });
    }, [deckRef, selectedPointWorldPos, selectionPanelOpen]);

    // Recalculate on viewState changes (pan/zoom)
    useEffect(() => {
        updateLine();
    }, [updateLine, viewState]);

    // Recalculate on window resize (debounced so deck.gl viewport updates first)
    useEffect(() => {
        if (!selectedPointWorldPos || !selectionPanelOpen) return;

        let timeoutId: ReturnType<typeof setTimeout>;
        const handleResize = () => {
            clearTimeout(timeoutId);
            timeoutId = setTimeout(updateLine, 60);
        };

        window.addEventListener('resize', handleResize);
        return () => {
            window.removeEventListener('resize', handleResize);
            clearTimeout(timeoutId);
        };
    }, [updateLine, selectedPointWorldPos, selectionPanelOpen]);

    if (!line) return null;

    const lineColor =
        theme === 'dark'
            ? 'rgba(255, 255, 255, 0.35)'
            : 'rgba(0, 0, 0, 0.25)';

    return (
        <svg
            style={{
                position: 'fixed',
                top: 0,
                left: 0,
                width: '100vw',
                height: '100vh',
                pointerEvents: 'none',
                zIndex: 15,
            }}
        >
            <line
                x1={line.x1}
                y1={line.y1}
                x2={line.x2}
                y2={line.y2}
                stroke={lineColor}
                strokeWidth={1}
                strokeDasharray="4 4"
            />
        </svg>
    );
};

export default SelectionConnector;

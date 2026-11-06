'use client';

import type { ReactNode } from 'react';

import { useMirrorMapStore, type MirrorEnginePanel } from '@/stores/useMirrorMapStore';

/**
 * Algorithmic Mirror (ADR-074): engine chrome the map HUD replaces (the top
 * bar, legend, timeline bar, summary map, search box) stays MOUNTED, so its
 * effects keep running, but is hidden until the viewer brings it back from
 * the HUD's settings popover ("Show engine panels").
 */
export default function MirrorEngineSlot({ panel, children }: { panel: MirrorEnginePanel; children: ReactNode }) {
    const shown = useMirrorMapStore((s) => s.enginePanels.has(panel));
    return (
        <div data-mirror-engine={panel} style={{ display: shown ? 'contents' : 'none' }}>
            {children}
        </div>
    );
}

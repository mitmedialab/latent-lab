import { create } from 'zustand';
import type { ClusterPoint, MirrorOverview } from '@/lib/brand/mirror/clusters';

/** A map point as the map formats it (FormattedData's shape, the parts the HUD reads). */
export type MirrorPoint = ClusterPoint & {
    id: number;
    x: number;
    y: number;
    group: string;
    /** The timeline slider value (Object.date epoch ms in date mode). */
    date: number;
    rawDate?: number;
};

/**
 * Algorithmic Mirror map HUD state (ADR-074, mirror-design/mirror-map.html).
 *
 * Only the Mirror build writes here: the HUD (components/brand/mirror/MapHud)
 * and the Mirror branches of the map (components/Visualization). Platform
 * and filescape never read a value that differs from the defaults below.
 *
 * Clusters are keyed by the label string the points carry (see
 * lib/brand/mirror/clusters.ts `clusterKeyOf`), so the HUD and the map
 * agree without passing point arrays around.
 */

export type MirrorCameraCommand =
    | { kind: 'in' }
    | { kind: 'out' }
    | { kind: 'fit' }
    | { kind: 'focus'; key: string };

/** Engine chrome the HUD replaces; each can be brought back from Settings. */
export type MirrorEnginePanel = 'legend' | 'timeline' | 'summary' | 'topbar' | 'search';

interface MirrorMapState {
    /** The cluster the panel is showing (null = overview). */
    selectedCluster: string | null;
    /** Cluster keys whose label matches the Ask box text (live, no request). */
    matchKeys: ReadonlySet<string>;
    /** Names: the biggest few, or as many as fit. */
    allNames: boolean;
    /** Colour: by platform, or one ink for every dot. */
    mono: boolean;
    /** Monotonic camera command for the map to apply once. */
    camera: { seq: number; cmd: MirrorCameraCommand | null };
    /** Zoom relative to the fitted view (1 = whole mirror), for the tag. */
    zoomFactor: number;
    /** The settings popover's slot the engine's tool rail portals into. */
    toolsHost: HTMLElement | null;
    /** Engine panels the viewer brought back from Settings. */
    enginePanels: ReadonlySet<MirrorEnginePanel>;
    /**
     * Published by the map: the formatted points (same keys and filter
     * values the dots use) and the cluster counts over what is visible.
     */
    points: readonly MirrorPoint[];
    overview: MirrorOverview | null;
}

interface MirrorMapStore extends MirrorMapState {
    selectCluster: (key: string | null, focus?: boolean) => void;
    setMatchKeys: (keys: ReadonlySet<string>) => void;
    setAllNames: (all: boolean) => void;
    setMono: (mono: boolean) => void;
    command: (cmd: MirrorCameraCommand) => void;
    setZoomFactor: (z: number) => void;
    setToolsHost: (el: HTMLElement | null) => void;
    toggleEnginePanel: (panel: MirrorEnginePanel) => void;
    publish: (points: readonly MirrorPoint[], overview: MirrorOverview | null) => void;
    reset: () => void;
}

const EMPTY: ReadonlySet<string> = new Set();

const initial: MirrorMapState = {
    selectedCluster: null,
    matchKeys: EMPTY,
    allNames: false,
    mono: false,
    camera: { seq: 0, cmd: null },
    zoomFactor: 1,
    toolsHost: null,
    enginePanels: new Set(),
    points: [],
    overview: null,
};

export const useMirrorMapStore = create<MirrorMapStore>((set) => ({
    ...initial,
    selectCluster: (key, focus = true) =>
        set((s) => ({
            selectedCluster: key,
            camera:
                key && focus
                    ? { seq: s.camera.seq + 1, cmd: { kind: 'focus', key } }
                    : s.camera,
        })),
    setMatchKeys: (keys) => set({ matchKeys: keys.size ? keys : EMPTY }),
    setAllNames: (allNames) => set({ allNames }),
    setMono: (mono) => set({ mono }),
    command: (cmd) => set((s) => ({ camera: { seq: s.camera.seq + 1, cmd } })),
    setZoomFactor: (z) =>
        set((s) => {
            const r = Math.round(z * 10) / 10;
            return r === s.zoomFactor ? s : { zoomFactor: r };
        }),
    setToolsHost: (toolsHost) => set({ toolsHost }),
    toggleEnginePanel: (panel) =>
        set((s) => {
            const next = new Set(s.enginePanels);
            if (next.has(panel)) next.delete(panel);
            else next.add(panel);
            return { enginePanels: next };
        }),
    publish: (points, overview) => set({ points, overview }),
    // toolsHost belongs to the mounted popover, not to a dataset.
    reset: () => set((s) => ({ ...initial, toolsHost: s.toolsHost, camera: s.camera })),
}));

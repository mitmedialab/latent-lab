/**
 * Session telemetry access store.
 *
 * The batching emit() lives in `useKioskTelemetry` (mounted once in
 * visualization.tsx). Many of the surfaces that need to emit telemetry events —
 * the deck.gl map, the search bar, the selection panel — are deeply nested
 * and/or fire from imperative (non-React) callbacks where prop-drilling an
 * `emit` function would be invasive. This store exposes the live emitter so
 * any component or handler can fire an event without threading props, matching
 * the codebase's Zustand conventions (ADR-005).
 *
 * visualization.tsx registers the real emitter via `setEmitter` when a kiosk
 * session is active and clears it (back to a no-op) otherwise, so non-kiosk
 * page loads never emit. The emitter itself (from useKioskTelemetry) still
 * enforces the consent tier, so calling `emitTelemetryEvent` outside a consented
 * kiosk session is a safe no-op.
 */
import { create } from 'zustand';
import type { TelemetryEvent } from '@/hooks/useKioskTelemetry';

type Emitter = (event: TelemetryEvent) => void;

const noop: Emitter = () => {};

interface KioskTelemetryStore {
    emit: Emitter;
    setEmitter: (fn: Emitter | null) => void;
}

export const useKioskTelemetryStore = create<KioskTelemetryStore>((set) => ({
    emit: noop,
    setEmitter: (fn) => set({ emit: fn ?? noop }),
}));

/**
 * Imperative emit helper for non-React call sites (deck.gl handlers, store
 * subscriptions). Never throws — telemetry must not crash or block the UI.
 */
export function emitTelemetryEvent(event: TelemetryEvent): void {
    try {
        useKioskTelemetryStore.getState().emit(event);
    } catch {
        // Swallow: a telemetry failure must never surface to the visitor.
    }
}

/**
 * `map.attribute_changed` trigger marker.
 *
 * Map view-attribute changes (size_by / color_by / thumbnails / snap_to_grid)
 * are observed centrally via a `useVisualizationConfigStore` subscription, so
 * the subscriber can't tell a user click from a chat-agent-driven mutation.
 * The chat-agent code path (`applyUiActions`) wraps its synchronous store
 * mutations with `setAttributeTrigger('chat_agent')`; because Zustand fires
 * subscribers synchronously inside `set`, the subscriber reads the correct
 * trigger. Defaults to 'user'.
 */
export type AttributeTrigger = 'user' | 'chat_agent' | 'default_load';

let attributeTrigger: AttributeTrigger = 'user';

export function setAttributeTrigger(trigger: AttributeTrigger): void {
    attributeTrigger = trigger;
}

export function getAttributeTrigger(): AttributeTrigger {
    return attributeTrigger;
}

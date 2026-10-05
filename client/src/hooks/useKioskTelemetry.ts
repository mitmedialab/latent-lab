/**
 * Session telemetry hook — batches client events to POST /telemetry-events.
 *
 * Used only when ?kiosk=chat or ?kiosk=full is set. Consent is gated by
 * useTelemetryConsent (sessionStorage); until the visitor chooses a tier,
 * events are queued in memory and flushed once consent is granted (or
 * dropped entirely if "none" is chosen).
 */
import { useCallback, useEffect, useRef } from 'react';
import api from '@/lib/api';
import { BASE_URL } from '@/constants';

export type ConsentTier = 'counts' | 'counts_text' | 'none';
export type KioskMode = 'chat' | 'full';

export interface TelemetryEvent {
    name: string;
    payload?: Record<string, any>;
    ts?: string;
}

interface UseKioskTelemetryArgs {
    visitorId: string | null;
    kioskMode: KioskMode;
    datasetId: number | null;
    consentTier: ConsentTier | null;
    appVersion?: string;
    flushIntervalMs?: number;
    // Emitted exactly once when the session ends (tab close / navigation /
    // unmount) and flushed via sendBeacon so it survives page teardown.
    // Pass `{ name: 'session.end' }` to record a reliable session boundary;
    // omit to disable. The caller is responsible for gating this to real
    // kiosk sessions (so it pairs with the session.start it emits).
    finalEvent?: TelemetryEvent;
}

interface QueuedEvent {
    ts: string;
    name: string;
    payload?: Record<string, any>;
}

const DEFAULT_FLUSH_MS = 10_000;
const MAX_QUEUE = 200;

// Free-text payload keys across all event types — the only fields that may
// carry visitor-/content-derived prose. Under the `counts` tier these are
// stripped entirely before the batch leaves the browser.
const FREE_TEXT_KEYS = [
    'query_text',
    'answer_text',
    'title',
    'topic_name',
] as const;
// Subset truncated to 1024 chars at emit time to stay under the 4 KB cap.
// Deliberately EXCLUDES answer_text: v1 sent the full answer (bounded only by
// the 4 KB payload cap) and it's a primary dependent variable under the
// counts_text tier, so truncating it would change v1 behavior and lose answer
// content. Only visitor-supplied / display strings that can be pasted long
// (query_text, title) and the short categorical topic_name are truncated.
const TRUNCATE_KEYS = ['query_text', 'title', 'topic_name'] as const;
const MAX_FREE_TEXT_LEN = 1024;

function truncateFreeText(payload?: Record<string, any>): Record<string, any> | undefined {
    if (!payload) return payload;
    let changed = false;
    const next: Record<string, any> = { ...payload };
    for (const k of TRUNCATE_KEYS) {
        const v = next[k];
        if (typeof v === 'string' && v.length > MAX_FREE_TEXT_LEN) {
            next[k] = v.slice(0, MAX_FREE_TEXT_LEN);
            changed = true;
        }
    }
    return changed ? next : payload;
}

function redactForCountsTier(ev: QueuedEvent): QueuedEvent {
    if (!ev.payload) return ev;
    const next: Record<string, any> = {};
    for (const [k, v] of Object.entries(ev.payload)) {
        if ((FREE_TEXT_KEYS as readonly string[]).includes(k)) continue;
        next[k] = v;
    }
    return { ...ev, payload: next };
}

export function useKioskTelemetry({
    visitorId,
    kioskMode,
    datasetId,
    consentTier,
    appVersion,
    flushIntervalMs = DEFAULT_FLUSH_MS,
    finalEvent,
}: UseKioskTelemetryArgs) {
    const queueRef = useRef<QueuedEvent[]>([]);
    const inFlightRef = useRef<boolean>(false);
    // Latest finalEvent without forcing the unload effect to re-register.
    const finalEventRef = useRef(finalEvent);
    finalEventRef.current = finalEvent;
    // Guards the final event to a single emit across the pagehide and
    // React-unmount paths (both can fire for one session end).
    const endedRef = useRef(false);

    const flush = useCallback(async () => {
        if (!visitorId || consentTier === null || consentTier === 'none')
            return;
        if (inFlightRef.current || queueRef.current.length === 0) return;

        const drained = queueRef.current.splice(0, queueRef.current.length);
        const events =
            consentTier === 'counts' ? drained.map(redactForCountsTier) : drained;

        inFlightRef.current = true;
        try {
            await api.post('/telemetry-events', {
                visitor_id: visitorId,
                dataset_id: datasetId,
                kiosk_mode: kioskMode,
                consent_tier: consentTier,
                app_version: appVersion,
                events,
            });
        } catch (err) {
            // Re-queue on failure but cap to avoid unbounded growth on
            // long server outages.
            const overflow = queueRef.current.length + drained.length - MAX_QUEUE;
            const tail = overflow > 0 ? drained.slice(overflow) : drained;
            queueRef.current = [...tail, ...queueRef.current];
            // eslint-disable-next-line no-console
            console.warn('session telemetry flush failed', err);
        } finally {
            inFlightRef.current = false;
        }
    }, [visitorId, consentTier, datasetId, kioskMode, appVersion]);

    const emit = useCallback(
        (event: TelemetryEvent) => {
            if (!visitorId) return;
            if (consentTier === 'none') return;
            const queued: QueuedEvent = {
                ts: event.ts ?? new Date().toISOString(),
                name: event.name,
                payload: truncateFreeText(event.payload),
            };
            queueRef.current.push(queued);
            if (queueRef.current.length > MAX_QUEUE) {
                queueRef.current.splice(
                    0,
                    queueRef.current.length - MAX_QUEUE
                );
            }
        },
        [visitorId, consentTier]
    );

    useEffect(() => {
        if (consentTier === null || consentTier === 'none') return;
        const id = window.setInterval(() => {
            void flush();
        }, flushIntervalMs);
        return () => window.clearInterval(id);
    }, [consentTier, flush, flushIntervalMs]);

    // Unload-safe flush. The interval flush uses an async request that the
    // browser cancels during page teardown, so on a real tab close it never
    // lands. navigator.sendBeacon is designed for exactly this — it hands the
    // POST to the browser to deliver after the page is gone.
    const flushViaBeacon = useCallback(() => {
        if (!visitorId || consentTier === null || consentTier === 'none')
            return;
        if (queueRef.current.length === 0) return;
        if (typeof navigator === 'undefined' || !navigator.sendBeacon) {
            void flush();
            return;
        }
        const drained = queueRef.current.splice(0, queueRef.current.length);
        const events =
            consentTier === 'counts'
                ? drained.map(redactForCountsTier)
                : drained;
        try {
            const body = JSON.stringify({
                visitor_id: visitorId,
                dataset_id: datasetId,
                kiosk_mode: kioskMode,
                consent_tier: consentTier,
                app_version: appVersion,
                events,
            });
            const ok = navigator.sendBeacon(
                `${BASE_URL}/telemetry-events`,
                new Blob([body], { type: 'application/json' })
            );
            // If the browser refused to queue the beacon, restore the events
            // so a later (non-unload) flush can retry.
            if (!ok) queueRef.current = [...drained, ...queueRef.current];
        } catch {
            queueRef.current = [...drained, ...queueRef.current];
        }
    }, [visitorId, consentTier, datasetId, kioskMode, appVersion, flush]);

    // Session end + unload flush. Emits `finalEvent` (e.g. session.end) exactly
    // once — on pagehide/beforeunload for hard closes, or on React unmount for
    // soft navigations — then flushes. Without this, a session.end emitted only
    // at unmount is queued but never transmitted before the page dies.
    useEffect(() => {
        if (!visitorId || consentTier === null || consentTier === 'none')
            return;
        endedRef.current = false;
        const endSession = () => {
            if (endedRef.current) return;
            endedRef.current = true;
            const fe = finalEventRef.current;
            if (fe) emit(fe);
        };
        const onUnload = () => {
            endSession();
            flushViaBeacon();
        };
        window.addEventListener('pagehide', onUnload);
        window.addEventListener('beforeunload', onUnload);
        return () => {
            window.removeEventListener('pagehide', onUnload);
            window.removeEventListener('beforeunload', onUnload);
            // Soft navigation / genuine unmount: the page stays alive, so emit
            // the final event (once) and flush asynchronously.
            endSession();
            void flush();
        };
    }, [visitorId, consentTier, emit, flush, flushViaBeacon]);

    return { emit, flush };
}

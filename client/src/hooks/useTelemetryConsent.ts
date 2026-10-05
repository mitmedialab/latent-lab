/**
 * Tracks the visitor's telemetry consent decision for a kiosk session.
 * Stored in sessionStorage so it persists across soft-navigations within a
 * single tab but does not bleed across browser sessions.
 */
import { useCallback, useEffect, useState } from 'react';
import { ConsentTier } from './useKioskTelemetry';

const STORAGE_KEY = 'latentlab.telemetryConsent';

function readStored(): ConsentTier | null {
    if (typeof window === 'undefined') return null;
    try {
        const raw = window.sessionStorage.getItem(STORAGE_KEY);
        if (raw === 'counts' || raw === 'counts_text' || raw === 'none')
            return raw;
        return null;
    } catch {
        return null;
    }
}

export function useTelemetryConsent(active: boolean) {
    const [tier, setTier] = useState<ConsentTier | null>(null);

    useEffect(() => {
        if (!active) {
            setTier(null);
            return;
        }
        setTier(readStored());
    }, [active]);

    const choose = useCallback((next: ConsentTier) => {
        try {
            window.sessionStorage.setItem(STORAGE_KEY, next);
        } catch {
            // sessionStorage may be unavailable (private mode / iframe with
            // strict storage partitioning); fall through with in-memory state.
        }
        setTier(next);
    }, []);

    return { tier, choose, needsDecision: active && tier === null };
}

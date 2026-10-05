import { useEffect, useRef, useState } from 'react';

/**
 * Return `value` at most once per `intervalMs`. During progressive loading the
 * inputs to expensive derivations (timeline init, cluster list, d3 contours)
 * change on every chunk; throttling coalesces those into ~1 recompute/sec while
 * still settling on the final value once updates stop. `intervalMs <= 0` is a
 * pass-through (used when not streaming).
 */
export function useThrottledValue<T>(value: T, intervalMs: number): T {
    const [throttled, setThrottled] = useState(value);
    const lastRef = useRef(0);
    const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    useEffect(() => {
        if (intervalMs <= 0) {
            setThrottled(value);
            return;
        }
        const now = Date.now();
        const elapsed = now - lastRef.current;
        if (elapsed >= intervalMs) {
            lastRef.current = now;
            setThrottled(value);
        } else {
            if (timerRef.current) clearTimeout(timerRef.current);
            timerRef.current = setTimeout(() => {
                lastRef.current = Date.now();
                setThrottled(value);
            }, intervalMs - elapsed);
        }
        return () => {
            if (timerRef.current) clearTimeout(timerRef.current);
        };
    }, [value, intervalMs]);

    return throttled;
}

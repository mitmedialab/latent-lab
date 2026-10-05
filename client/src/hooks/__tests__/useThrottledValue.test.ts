import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useThrottledValue } from '../useThrottledValue';

describe('useThrottledValue', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('passes through immediately when interval <= 0', () => {
        const { result, rerender } = renderHook(
            ({ v }) => useThrottledValue(v, 0),
            { initialProps: { v: 1 } }
        );
        rerender({ v: 2 });
        expect(result.current).toBe(2);
    });

    it('throttles intermediate updates but settles on the final value', () => {
        const { result, rerender } = renderHook(
            ({ v }) => useThrottledValue(v, 1000),
            { initialProps: { v: 0 } }
        );
        expect(result.current).toBe(0);

        rerender({ v: 1 }); // within window → held
        expect(result.current).toBe(0);
        rerender({ v: 2 }); // still within window → held

        act(() => {
            vi.advanceTimersByTime(1000);
        });
        expect(result.current).toBe(2); // settled on latest
    });
});

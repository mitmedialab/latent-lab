import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

import { useFontReady } from '../useFontReady';

const SPEC = "500 14px 'Instrument Sans'";

/** Install a stand-in for the CSS Font Loading API on jsdom's document. */
function installFonts(load: (spec: string) => Promise<unknown[]>) {
    Object.defineProperty(document, 'fonts', {
        value: { load },
        configurable: true,
    });
}

afterEach(() => {
    // jsdom has no `document.fonts`; put it back that way.
    delete (document as unknown as { fonts?: unknown }).fonts;
});

describe('useFontReady', () => {
    it('stays false where the Font Loading API is missing (jsdom, SSR)', () => {
        const { result } = renderHook(() => useFontReady(SPEC));
        expect(result.current).toBe(false);
    });

    it('never asks for a font without a spec', () => {
        const load = vi.fn().mockResolvedValue([{}]);
        installFonts(load);
        const { result } = renderHook(() => useFontReady(null));
        expect(result.current).toBe(false);
        expect(load).not.toHaveBeenCalled();
    });

    it('flips to true once the face has loaded', async () => {
        const load = vi.fn().mockResolvedValue([{ family: 'Instrument Sans' }]);
        installFonts(load);
        const { result } = renderHook(() => useFontReady(SPEC));
        expect(result.current).toBe(false);
        await waitFor(() => expect(result.current).toBe(true));
        expect(load).toHaveBeenCalledWith(SPEC);
    });

    it('stays false when no @font-face matches the spec', async () => {
        // `load()` resolves with an empty list when the family is not on the
        // page at all — the fallback face is then the right rendering.
        const load = vi.fn().mockResolvedValue([]);
        installFonts(load);
        const { result } = renderHook(() => useFontReady(SPEC));
        await waitFor(() => expect(load).toHaveBeenCalled());
        await new Promise((r) => setTimeout(r, 0));
        expect(result.current).toBe(false);
    });

    it('swallows a rejected load and keeps the fallback', async () => {
        const load = vi.fn().mockRejectedValue(new Error('offline'));
        installFonts(load);
        const { result } = renderHook(() => useFontReady(SPEC));
        await waitFor(() => expect(load).toHaveBeenCalled());
        await new Promise((r) => setTimeout(r, 0));
        expect(result.current).toBe(false);
    });
});

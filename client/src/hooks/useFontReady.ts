import { useEffect, useState } from 'react';

/**
 * True once the font named by `spec` (a CSS font shorthand such as
 * `500 14px 'Instrument Sans'`) has loaded.
 *
 * Text that is rasterised on a canvas does not reflow when a web font
 * arrives: deck.gl's TextLayer builds its glyph atlas with a 2D canvas, so a
 * layer created while the brand face is still downloading keeps the fallback
 * face for good. A layer that reads this flag can start on the fallback and
 * switch (deck rebuilds the atlas when `fontFamily` changes) exactly once.
 *
 * Stays false with no spec, during SSR, and wherever the CSS Font Loading
 * API is missing (old browsers, jsdom). `load()` resolves with an empty
 * list when no @font-face matches, which is also "not ready" — the face is
 * then not on the page at all and the fallback is the right rendering.
 */
export function useFontReady(spec: string | null): boolean {
    const [ready, setReady] = useState(false);

    useEffect(() => {
        if (!spec || ready) return;
        if (typeof document === 'undefined') return;
        const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
        if (!fonts || typeof fonts.load !== 'function') return;

        let cancelled = false;
        fonts
            .load(spec)
            .then((faces) => {
                if (!cancelled && faces.length > 0) setReady(true);
            })
            .catch(() => {
                /* keep the fallback face */
            });
        return () => {
            cancelled = true;
        };
    }, [spec, ready]);

    return ready;
}

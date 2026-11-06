/**
 * Backdrop for Mirror's full-page screens (ADR-074, Nothing-style direction):
 * pure black with a faint platform-coloured wallpaper so the frosted-glass
 * widgets have something to frost. No aurora, no grain. Never used on the
 * map canvas. The props are kept for callers; the wallpaper is fixed.
 */
// eslint-disable-next-line @typescript-eslint/no-unused-vars
export default function Atmosphere(_props: { seed?: number; intensity?: number } = {}) {
    return <div className="am-atmosphere" aria-hidden />;
}

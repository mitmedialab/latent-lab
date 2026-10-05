/**
 * Landing-only surfaces (ADR-074).
 *
 * Filescape exists only as the DMG. Its WEB build is a landing page with a
 * download button and nothing else, so app routes must not be reachable
 * there. Next's App Router cannot exclude routes per build, so the
 * guarantee is layered: the server already opens no ingest door on the
 * filescape/web surface (shared/app_registry.py), and the middleware uses
 * this module to send every non-landing path back to `/`.
 *
 * Pure functions, unit-tested in surfaceGuard.test.ts.
 */

export type Surface = 'web' | 'electron';

/** Brands whose web surface is a landing page only. */
const LANDING_ONLY_ON_WEB = new Set(['filescape']);

export function isLandingOnlySurface(brand: string, surface: string): boolean {
    return surface === 'web' && LANDING_ONLY_ON_WEB.has(brand);
}

/**
 * Paths a landing-only surface still serves: the landing itself, brand
 * assets, and static files (anything with an extension — icons, manifest,
 * robots). Next internals and `/api` are excluded by the middleware
 * matcher before this runs.
 */
export function isLandingPath(pathname: string): boolean {
    if (pathname === '/') return true;
    if (pathname.startsWith('/brand/')) return true;
    const last = pathname.slice(pathname.lastIndexOf('/') + 1);
    return last.includes('.');
}

/** Whether the middleware should redirect this request to the landing. */
export function shouldRedirectToLanding(pathname: string, brand: string, surface: string): boolean {
    return isLandingOnlySurface(brand, surface) && !isLandingPath(pathname);
}

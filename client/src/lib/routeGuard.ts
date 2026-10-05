/**
 * Which app routes require a signed-in session, and where to send a visitor
 * who hasn't got one.
 *
 * The gate used to be written inline in the middleware, where it never
 * fired: `/upload`, `/upload-progress`, `/csv-preview` and `/files-preview`
 * are all single-segment paths, exactly the shape of a dataset page
 * (`/[dataset]`), so the "don't gate dataset routes" exemption swallowed
 * every one of them. Anonymous visitors walked straight into the upload
 * screens and only found out at the POST, which answers 401
 * "Authentication required to upload datasets" — on Algorithmic Mirror,
 * whose landing CTA links directly to /upload, that was the entire flow,
 * surfacing as a bare "Something went wrong" toast.
 *
 * Reserved app routes are now matched FIRST; only what is left over can be
 * a dataset slug. Static routes win over `/[dataset]` in the App Router
 * anyway, so a dataset can never be reachable at one of these paths.
 *
 * Pure functions, unit-tested in routeGuard.test.ts.
 */

/** Routes that only make sense for a signed-in user. */
export const PROTECTED_PATHS = [
    '/csv-preview',
    '/files-preview',
    '/upload',
    '/upload-progress',
] as const;

/**
 * Never gated, even though they are app routes: `/app` renders its own
 * login affordance, and `/embed` sets the session cookie itself (tenant
 * iframe SSO, ADR-053) — bouncing either would break the embed handoff.
 */
export const UNGATED_PATHS = ['/app', '/embed'] as const;

function matchesPrefix(pathname: string, paths: readonly string[]): boolean {
    return paths.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

/** Whether this path is one of the reserved, session-only app routes. */
export function requiresAuth(pathname: string): boolean {
    if (matchesPrefix(pathname, UNGATED_PATHS)) return false;
    return matchesPrefix(pathname, PROTECTED_PATHS);
}

/**
 * Sanitize a `next=` destination before redirecting to it. Only same-origin
 * absolute paths are honoured, so the parameter can't be used to bounce a
 * visitor off-site after login. Returns null when the value is unusable.
 */
export function safeNextPath(next: string | null | undefined): string | null {
    if (!next) return null;
    // Reject protocol-relative ("//evil.com") and absolute URLs outright.
    if (!next.startsWith('/') || next.startsWith('//')) return null;
    if (next.includes('\\')) return null;
    return next;
}

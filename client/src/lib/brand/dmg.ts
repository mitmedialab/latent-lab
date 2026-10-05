/**
 * Where a filescape build points its download button (ADR-074).
 *
 * The app server publishes `FILESCAPE_DMG_URL` through `GET /v1/app` so a
 * release can be pointed at without rebuilding the image, and that stays
 * the value that wins.
 *
 * But filescape on the web is a landing page and nothing else — the
 * registry gives its web surface no upload doors, and the middleware sends
 * every other path back to `/`. So a deployment may reasonably run the
 * client container alone: no app server, and therefore no database, no
 * object storage and no cloud credentials sitting on a public marketing
 * box. `page.tsx` already degrades to `download_url: null` when the API is
 * unreachable, which renders the button inert — this build-time constant
 * is the carrier of last resort for that shape of deployment.
 */

/** Trim to a usable URL, or null for anything blank/absent. */
const clean = (value: string | null | undefined): string | null =>
    typeof value === 'string' && value.trim() ? value.trim() : null;

/**
 * Resolve the DMG link from the two possible carriers.
 *
 * @param published `download_url` from `GET /v1/app` (null when the app
 *   server is absent, unreachable, or has no `FILESCAPE_DMG_URL` set).
 * @param baked `NEXT_PUBLIC_FILESCAPE_DMG_URL`, inlined at `next build`.
 * @returns the URL to link, or null to render the inert "coming soon".
 */
export function resolveDmgUrl(
    published: string | null | undefined,
    baked: string | null | undefined,
): string | null {
    return clean(published) ?? clean(baked);
}

/** Minimal shape of `fetch` this module needs — injectable for tests. */
export type HeadFetch = (
    url: string,
    init: { method: 'HEAD'; next?: { revalidate: number } },
) => Promise<{ status: number }>;

/**
 * Only link a download that exists.
 *
 * The stable object is written only for a notarized build (an unsigned one
 * reads as "damaged" to Gatekeeper), so between the URL being baked and the
 * first notarized publish the address is a 404. A `HEAD` decides whether to
 * render the link at all; a definite 404/410 → null, which the landing
 * renders as the inert "Download coming soon". Anything else — 200, a
 * transient 5xx, a network failure — keeps the link: the page must never go
 * dark because the bucket hiccuped. Cached for 60 s so a new release shows
 * within a minute without a fetch per visitor.
 */
export async function publishedDmgUrl(
    url: string | null,
    fetchImpl: HeadFetch = fetch as unknown as HeadFetch,
): Promise<string | null> {
    if (!url) return null;
    try {
        const res = await fetchImpl(url, { method: 'HEAD', next: { revalidate: 60 } });
        return res.status === 404 || res.status === 410 ? null : url;
    } catch {
        return url;
    }
}

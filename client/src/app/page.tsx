import { BASE_URL } from '@/constants';
import PlatformLanding from '@/components/brand/platform/Landing';
import FilescapeLanding from '@/components/brand/filescape/Landing';
import MirrorLanding from '@/components/brand/mirror/Landing';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { publishedDmgUrl, resolveDmgUrl } from '@/lib/brand/dmg';

/**
 * Root landing per brand (ADR-074).
 *
 *   platform  → the neutral platform landing
 *   filescape → the filescape landing: on the web surface it is the whole
 *               product (a download page); the middleware sends every
 *               other path back here.
 *
 * The download URL is deploy-time config published by GET /v1/app, so a
 * release can be pointed at without rebuilding the image. A client-only
 * filescape deployment (landing page, no app server) has no such endpoint
 * to read, so NEXT_PUBLIC_FILESCAPE_DMG_URL backs it at build time, and the
 * link is rendered only once the object actually exists — see lib/brand/dmg.
 */

interface AppMeta {
    download_url: string | null;
    sample_dataset_slug: string | null;
}

async function fetchAppMeta(): Promise<AppMeta> {
    const empty: AppMeta = { download_url: null, sample_dataset_slug: null };
    try {
        const response = await fetch(`${BASE_URL}/v1/app`, {
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
        });
        if (!response.ok) return empty;
        const data = await response.json();
        const str = (v: unknown) => (typeof v === 'string' && v ? v : null);
        return { download_url: str(data?.download_url), sample_dataset_slug: str(data?.sample_dataset_slug) };
    } catch {
        return empty;
    }
}

export default async function Home() {
    if (ACTIVE_BRAND.slug === 'filescape') {
        const meta = await fetchAppMeta();
        // Only a notarized build is ever placed at the stable URL, so it may
        // not exist yet: confirm before linking, else "coming soon".
        const downloadUrl = await publishedDmgUrl(
            resolveDmgUrl(meta.download_url, process.env.NEXT_PUBLIC_FILESCAPE_DMG_URL),
        );
        return <FilescapeLanding downloadUrl={downloadUrl} />;
    }
    if (ACTIVE_BRAND.slug === 'mirror') {
        const meta = await fetchAppMeta();
        return <MirrorLanding sampleDatasetSlug={meta.sample_dataset_slug} />;
    }
    return <PlatformLanding />;
}

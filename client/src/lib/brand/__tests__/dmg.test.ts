import { describe, expect, it } from 'vitest';

import { publishedDmgUrl, resolveDmgUrl } from '@/lib/brand/dmg';

const API = 'https://cdn.example/filescape-1.2.dmg';
const BAKED = 'https://downloads.example.com/filescape.dmg';

describe('resolveDmgUrl', () => {
    it('prefers the value published by GET /v1/app', () => {
        // A running app server can be repointed at a new release without a
        // rebuild, so it must win over whatever the image was built with.
        expect(resolveDmgUrl(API, BAKED)).toBe(API);
    });

    it('falls back to the baked URL when the API serves none', () => {
        // Client-only deployment: page.tsx caught the failed fetch and
        // handed us null.
        expect(resolveDmgUrl(null, BAKED)).toBe(BAKED);
        expect(resolveDmgUrl(undefined, BAKED)).toBe(BAKED);
    });

    it('treats blank and whitespace-only values as absent', () => {
        // An unset compose variable arrives as '' through the build arg.
        expect(resolveDmgUrl('', BAKED)).toBe(BAKED);
        expect(resolveDmgUrl('   ', BAKED)).toBe(BAKED);
        expect(resolveDmgUrl(null, '')).toBeNull();
        expect(resolveDmgUrl(null, '  ')).toBeNull();
    });

    it('returns null when neither carrier has a URL', () => {
        // The landing renders an inert "coming soon" rather than a dead link.
        expect(resolveDmgUrl(null, undefined)).toBeNull();
    });

    it('trims surrounding whitespace off a usable URL', () => {
        expect(resolveDmgUrl(`  ${API}\n`, null)).toBe(API);
        expect(resolveDmgUrl(null, ` ${BAKED} `)).toBe(BAKED);
    });
});

describe('publishedDmgUrl', () => {
    const head = (status: number) => {
        const calls: unknown[] = [];
        const impl = async (url: string, init: unknown) => {
            calls.push([url, init]);
            return { status };
        };
        return { impl, calls };
    };

    it('keeps the link when the object exists', async () => {
        const { impl, calls } = head(200);
        expect(await publishedDmgUrl(BAKED, impl)).toBe(BAKED);
        // A HEAD, cached: no visitor pays for a 400 MB GET, and a new release
        // shows within a minute.
        expect(calls).toEqual([[BAKED, { method: 'HEAD', next: { revalidate: 60 } }]]);
    });

    it('withholds the link while nothing has been published there', async () => {
        // The stable object only appears with the first notarized build.
        expect(await publishedDmgUrl(BAKED, head(404).impl)).toBeNull();
        expect(await publishedDmgUrl(BAKED, head(410).impl)).toBeNull();
    });

    it('never darkens the page for a bucket hiccup', async () => {
        expect(await publishedDmgUrl(BAKED, head(503).impl)).toBe(BAKED);
        expect(await publishedDmgUrl(BAKED, head(403).impl)).toBe(BAKED);
        const failing = async () => {
            throw new Error('ECONNRESET');
        };
        expect(await publishedDmgUrl(BAKED, failing)).toBe(BAKED);
    });

    it('does not probe when there is no URL to begin with', async () => {
        const { impl, calls } = head(200);
        expect(await publishedDmgUrl(null, impl)).toBeNull();
        expect(calls).toEqual([]);
    });
});

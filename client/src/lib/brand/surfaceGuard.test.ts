import { describe, expect, it } from 'vitest';

import { isLandingOnlySurface, isLandingPath, shouldRedirectToLanding } from './surfaceGuard';

describe('isLandingOnlySurface', () => {
    it('is true only for filescape on the web', () => {
        expect(isLandingOnlySurface('filescape', 'web')).toBe(true);
        expect(isLandingOnlySurface('filescape', 'electron')).toBe(false);
        expect(isLandingOnlySurface('platform', 'web')).toBe(false);
        expect(isLandingOnlySurface('mirror', 'web')).toBe(false);
    });
});

describe('isLandingPath', () => {
    it('allows the landing, brand assets and static files', () => {
        expect(isLandingPath('/')).toBe(true);
        expect(isLandingPath('/brand/filescape/glyph.svg')).toBe(true);
        expect(isLandingPath('/favicon.ico')).toBe(true);
        expect(isLandingPath('/apple-touch-icon.png')).toBe(true);
        expect(isLandingPath('/robots.txt')).toBe(true);
    });

    it('rejects app routes', () => {
        for (const p of ['/app', '/upload', '/upload-progress', '/account', '/device', '/login', '/embed', '/my-dataset', '/research']) {
            expect(isLandingPath(p)).toBe(false);
        }
    });
});

describe('shouldRedirectToLanding', () => {
    it('redirects app routes only on the landing-only surface', () => {
        expect(shouldRedirectToLanding('/app', 'filescape', 'web')).toBe(true);
        expect(shouldRedirectToLanding('/upload', 'filescape', 'web')).toBe(true);
        expect(shouldRedirectToLanding('/', 'filescape', 'web')).toBe(false);
        expect(shouldRedirectToLanding('/brand/filescape/favicon.svg', 'filescape', 'web')).toBe(false);
        // The DMG is the product: everything stays reachable there.
        expect(shouldRedirectToLanding('/app', 'filescape', 'electron')).toBe(false);
        // Other brands are unaffected on the web.
        expect(shouldRedirectToLanding('/app', 'platform', 'web')).toBe(false);
        expect(shouldRedirectToLanding('/app', 'mirror', 'web')).toBe(false);
    });
});

import { NextResponse, type NextRequest } from 'next/server';

import { ACTIVE_BRAND, ACTIVE_SURFACE } from '@/lib/brand/registry';
import { shouldRedirectToLanding } from '@/lib/brand/surfaceGuard';
import { requiresAuth } from '@/lib/routeGuard';
import { hasValidSession } from '@/lib/sessionToken';

// CSP frame-ancestors allowlist for iframe SSO (ADR-053). Set
// EMBED_FRAME_ANCESTORS to a space-separated origin list (e.g.
// "https://partner.example.com https://staging.partner.example.com") to allow
// those origins to embed LatentLab. Empty / unset = framing denied.
const FRAME_ANCESTORS = (process.env.EMBED_FRAME_ANCESTORS || '').trim();
const EMBEDDABLE_PATH_PREFIXES = ['/embed', '/app'];

function applyEmbedHeaders(res: NextResponse, pathname: string): NextResponse {
    const embeddable = EMBEDDABLE_PATH_PREFIXES.some(
        (p) => pathname === p || pathname.startsWith(`${p}/`),
    );
    if (embeddable && FRAME_ANCESTORS) {
        // `'self'` keeps direct browser access working; the rest is the
        // operator-configured tenant origin list.
        res.headers.set(
            'Content-Security-Policy',
            `frame-ancestors 'self' ${FRAME_ANCESTORS};`,
        );
    } else {
        // Lock down framing for everything else.
        res.headers.set('Content-Security-Policy', "frame-ancestors 'none';");
    }
    return res;
}

export default async function middleware(req: NextRequest) {
    const { nextUrl } = req;
    const pathname = nextUrl.pathname;

    // Landing-only surface (ADR-074): filescape on the web is a download
    // page, not the app. Every non-landing path goes back to `/`. Decided
    // from build-time constants, so it costs nothing per request; the
    // server independently opens no ingest door on this surface.
    if (shouldRedirectToLanding(pathname, ACTIVE_BRAND.slug, ACTIVE_SURFACE)) {
        return applyEmbedHeaders(NextResponse.redirect(new URL('/', nextUrl)), pathname);
    }

    // Which routes need a session lives in @/lib/routeGuard (unit-tested);
    // how the session cookie is read, in @/lib/sessionToken (getToken()
    // cannot read this app's tokens — see that module).
    // /app and /embed stay open so the embed flow can land on /app without
    // a redirect bounce; the embed POST handler is responsible for setting
    // the session cookie before any /app render runs.
    if (requiresAuth(pathname) && !(await hasValidSession(req.cookies))) {
        // Carry the intended destination so the login modal on /app can
        // hand the visitor back to it — the Algorithmic Mirror landing
        // links straight to /upload, and dropping them on the homescreen
        // with no way back ends the flow.
        const destination = new URL('/app', nextUrl);
        destination.searchParams.set('login', 'true');
        destination.searchParams.set('next', `${pathname}${nextUrl.search}`);
        return applyEmbedHeaders(NextResponse.redirect(destination), pathname);
    }

    return applyEmbedHeaders(NextResponse.next(), pathname);
}

export const config = {
    matcher: ['/((?!api|_next/static|_next/image|favicon.ico).*)'],
};

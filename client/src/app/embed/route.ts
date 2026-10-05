/**
 * Iframe SSO entrypoint (ADR-053).
 *
 * The partner renders a hidden HTML form in their iframe wrapper that posts
 * `{ tenant_slug, tenant_jwt }` to this URL when the user lands on a
 * page containing the LatentLab embed. We:
 *
 *   1. Forward the tenant JWT to FastAPI's `/v1/auth/tenant-exchange`,
 *      which verifies it (RS256 against the tenant's stored public
 *      key), auto-provisions a LatentLab user if needed, and mints a
 *      NextAuth-compatible HS256 JWT.
 *   2. Set that JWT as the `authjs.session-token` cookie on the
 *      LatentLab origin so the existing `verify_next_auth_jwt` flow
 *      treats the user as logged in.
 *   3. Redirect into `/app`.
 *
 * The tenant JWT only lives in the POST body — never in a URL query
 * string and never in the browser address bar after this redirect.
 */

import { NextRequest, NextResponse } from 'next/server';
import { BASE_URL } from '@/constants';

// 30-day window matches NextAuth's session.maxAge.
const COOKIE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60;

export async function POST(request: NextRequest) {
    const form = await request.formData();
    const tenantSlug = form.get('tenant_slug')?.toString();
    const tenantJwt = form.get('tenant_jwt')?.toString();

    if (!tenantSlug || !tenantJwt) {
        return NextResponse.json(
            { error: 'Missing tenant_slug or tenant_jwt' },
            { status: 400 },
        );
    }

    // Server-side call to the FastAPI exchange endpoint.
    let exchangeResp: Response;
    try {
        exchangeResp = await fetch(`${BASE_URL}/v1/auth/tenant-exchange`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                tenant_slug: tenantSlug,
                tenant_jwt: tenantJwt,
            }),
        });
    } catch (err) {
        return NextResponse.json(
            { error: `Tenant exchange unreachable: ${(err as Error).message}` },
            { status: 502 },
        );
    }

    if (!exchangeResp.ok) {
        const detail = await exchangeResp.text().catch(() => '');
        return NextResponse.json(
            { error: 'Tenant exchange rejected', detail },
            { status: exchangeResp.status },
        );
    }

    const data = (await exchangeResp.json()) as {
        jwt: string;
        user_id: number;
        email: string;
    };

    // Mint a redirect to /app with the session cookie attached.
    const redirectTo = new URL('/app', request.nextUrl.origin);
    const response = NextResponse.redirect(redirectTo, { status: 303 });

    const isSecure = request.nextUrl.protocol === 'https:';
    const cookieName = isSecure
        ? '__Secure-authjs.session-token'
        : 'authjs.session-token';

    response.cookies.set(cookieName, data.jwt, {
        httpOnly: true,
        secure: isSecure,
        // SameSite=None lets the cookie ride a top-level navigation
        // initiated from the embedding page (the partner). Required for
        // iframe scenarios where the host origin differs.
        sameSite: 'none',
        path: '/',
        maxAge: COOKIE_MAX_AGE_SECONDS,
    });

    return response;
}

export async function GET() {
    // GET is intentionally not supported: tokens must travel in a POST
    // body so they don't leak into URLs / referrers / access logs.
    return NextResponse.json(
        { error: 'POST required (tenant_slug + tenant_jwt as form fields)' },
        { status: 405 },
    );
}

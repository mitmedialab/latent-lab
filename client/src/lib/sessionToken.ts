import * as jose from 'jose';

/**
 * Reading the Auth.js session cookie the way THIS app writes it.
 *
 * `getToken()` from next-auth/jwt cannot do it: Auth.js v5 stores an
 * encrypted JWE by default and `getToken` decrypts, but lib/auth.ts
 * overrides `jwt.encode`/`jwt.decode` to emit a plain HS256-signed JWS (so
 * the FastAPI side can verify it with PyJWT — see
 * app_server/api/v1/auth/utils.py). `getToken` also defaults to the
 * insecure cookie name, while a production HTTPS deployment gets
 * `__Secure-authjs.session-token`. Both mismatches make it return null for
 * every request, signed in or not — which is why the middleware's auth
 * gate has to verify the token itself rather than call it.
 *
 * Cookie names and algorithm are kept deliberately in lockstep with
 * verify_next_auth_jwt() on the server, so the middleware admits exactly
 * what the API will admit.
 */

/** Both names Auth.js uses, secure context first. */
export const SESSION_COOKIE_NAMES = [
    '__Secure-authjs.session-token',
    'authjs.session-token',
] as const;

export interface CookieReader {
    get(name: string): { value: string } | undefined;
}

export function readSessionCookie(cookies: CookieReader): string | null {
    for (const name of SESSION_COOKIE_NAMES) {
        const value = cookies.get(name)?.value;
        if (value) return value;
    }
    return null;
}

let warnedMissingSecret = false;

/**
 * Whether the request carries a valid session. Verifies the HS256
 * signature with AUTH_SECRET, exactly as lib/auth.ts signed it.
 *
 * If AUTH_SECRET is missing from the environment nothing can be verified
 * — and nothing can have been signed either, since lib/auth.ts refuses to
 * load without it — so the gate fails CLOSED: no request has a session.
 * (It used to fall back to "a cookie is present", which let any
 * `authjs.session-token` cookie through on a misconfigured deployment.)
 * The misconfiguration is logged once so the operator sees it.
 */
export async function hasValidSession(cookies: CookieReader): Promise<boolean> {
    const token = readSessionCookie(cookies);
    if (!token) return false;

    const secret = process.env.AUTH_SECRET;
    if (!secret) {
        if (!warnedMissingSecret) {
            warnedMissingSecret = true;
            console.error(
                'AUTH_SECRET is not set: no session can be verified, so every gated route is refused. ' +
                    'Set AUTH_SECRET in the client environment.'
            );
        }
        return false;
    }

    try {
        await jose.jwtVerify(token, new TextEncoder().encode(secret), {
            algorithms: ['HS256'],
        });
        return true;
    } catch {
        return false;
    }
}

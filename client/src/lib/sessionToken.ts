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

/**
 * Whether the request carries a valid session. Verifies the HS256
 * signature with AUTH_SECRET, exactly as lib/auth.ts signed it.
 *
 * If AUTH_SECRET is missing from the environment we cannot verify
 * anything; rather than lock every user out of the app, fall back to
 * "a session cookie is present" and let the API reject it. A
 * misconfigured deployment then behaves as it did before this gate
 * existed instead of becoming unusable.
 */
export async function hasValidSession(cookies: CookieReader): Promise<boolean> {
    const token = readSessionCookie(cookies);
    if (!token) return false;

    const secret = process.env.AUTH_SECRET;
    if (!secret) return true;

    try {
        await jose.jwtVerify(token, new TextEncoder().encode(secret), {
            algorithms: ['HS256'],
        });
        return true;
    } catch {
        return false;
    }
}

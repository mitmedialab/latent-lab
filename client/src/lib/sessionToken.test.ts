// @vitest-environment node
//
// jsdom's TextEncoder returns a Uint8Array from another realm, which
// jose rejects; the middleware runs on the Edge runtime, not in a DOM,
// so node is both the correct and the working environment here.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import * as jose from 'jose';

import { hasValidSession, readSessionCookie } from './sessionToken';

const SECRET = 'a'.repeat(64);

/** Sign a token exactly as lib/auth.ts's jwt.encode override does. */
async function sign(secret = SECRET, alg = 'HS256'): Promise<string> {
    return new jose.SignJWT({ sub: '7', email: 'a@b.test' })
        .setProtectedHeader({ alg })
        .setIssuedAt()
        .setExpirationTime('30d')
        .sign(new TextEncoder().encode(secret));
}

function cookies(jar: Record<string, string>) {
    return { get: (name: string) => (name in jar ? { value: jar[name] } : undefined) };
}

describe('readSessionCookie', () => {
    it('prefers the secure cookie name, and falls back to the plain one', () => {
        expect(readSessionCookie(cookies({ '__Secure-authjs.session-token': 'x' }))).toBe('x');
        expect(readSessionCookie(cookies({ 'authjs.session-token': 'y' }))).toBe('y');
        expect(
            readSessionCookie(
                cookies({ '__Secure-authjs.session-token': 'x', 'authjs.session-token': 'y' }),
            ),
        ).toBe('x');
        expect(readSessionCookie(cookies({}))).toBeNull();
    });
});

describe('hasValidSession', () => {
    const previous = process.env.AUTH_SECRET;
    beforeEach(() => {
        process.env.AUTH_SECRET = SECRET;
    });
    afterEach(() => {
        if (previous === undefined) delete process.env.AUTH_SECRET;
        else process.env.AUTH_SECRET = previous;
    });

    it('accepts the HS256 token this app signs, under either cookie name', async () => {
        const token = await sign();
        // The regression getToken() caused: a production deployment sets
        // the __Secure- name, which getToken never even looked at.
        await expect(hasValidSession(cookies({ '__Secure-authjs.session-token': token }))).resolves.toBe(true);
        await expect(hasValidSession(cookies({ 'authjs.session-token': token }))).resolves.toBe(true);
    });

    it('rejects no cookie, a garbage cookie and a foreign signature', async () => {
        await expect(hasValidSession(cookies({}))).resolves.toBe(false);
        await expect(hasValidSession(cookies({ 'authjs.session-token': 'not-a-jwt' }))).resolves.toBe(false);
        const foreign = await sign('b'.repeat(64));
        await expect(hasValidSession(cookies({ 'authjs.session-token': foreign }))).resolves.toBe(false);
    });

    it('rejects an expired token', async () => {
        const expired = await new jose.SignJWT({ sub: '7' })
            .setProtectedHeader({ alg: 'HS256' })
            .setIssuedAt(0)
            .setExpirationTime(1)
            .sign(new TextEncoder().encode(SECRET));
        await expect(hasValidSession(cookies({ 'authjs.session-token': expired }))).resolves.toBe(false);
    });

    it('fails closed when AUTH_SECRET is unset: no cookie can be a session', async () => {
        delete process.env.AUTH_SECRET;
        const error = vi.spyOn(console, 'error').mockImplementation(() => {});
        try {
            // A cookie nobody could have signed is not a session — this used
            // to pass on presence alone.
            await expect(hasValidSession(cookies({ 'authjs.session-token': 'anything' }))).resolves.toBe(false);
            const signed = await sign();
            await expect(hasValidSession(cookies({ 'authjs.session-token': signed }))).resolves.toBe(false);
            await expect(hasValidSession(cookies({}))).resolves.toBe(false);
            // The misconfiguration is reported, once.
            expect(error).toHaveBeenCalledTimes(1);
            expect(error.mock.calls[0][0]).toMatch(/AUTH_SECRET is not set/);
        } finally {
            error.mockRestore();
        }
    });
});

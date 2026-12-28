import NextAuth, { type DefaultSession } from 'next-auth';
import CredentialsProvider from 'next-auth/providers/credentials';
import { FastAPIAdapter } from './fastapi-adapter';
import * as jose from 'jose';
import type { JWT } from 'next-auth/jwt'; // ADD THIS
import type { JWTEncodeParams, JWTDecodeParams } from 'next-auth/jwt'; // ADD THIS
import { BASE_URL } from '@/constants';

// The HMAC key every session token is signed with. Without AUTH_SECRET
// the key would be the empty string — a token anyone can forge — so a
// RUNNING server refuses to load this module instead. `next build` also
// evaluates it (collecting page data) and a build has no secrets: the
// Docker image is built without one and the desktop app generates its
// AUTH_SECRET on first run (electron-app/native/setup.js), so the build
// phase is the one exemption. The middleware's session gate fails closed
// on the same condition (lib/sessionToken.ts).
const AUTH_SECRET = process.env.AUTH_SECRET || '';
if (!AUTH_SECRET && process.env.NEXT_PHASE !== 'phase-production-build') {
    throw new Error(
        'AUTH_SECRET is not set. The client cannot sign or verify sessions without it: ' +
            'set AUTH_SECRET in the client environment (generate one with `openssl rand -hex 32`) ' +
            'to the same value the app server uses.'
    );
}
const secret = new TextEncoder().encode(AUTH_SECRET);

declare module 'next-auth' {
    interface Session extends DefaultSession {
        user: {
            id: string;
            username?: string | null;
            full_name?: string | null;
            email_verified?: string | null;
            is_active?: boolean;
        } & DefaultSession['user'];
    }
}

export const authOptions = {
    // Keep the adapter for user-related operations
    adapter: FastAPIAdapter(),
    providers: [
        CredentialsProvider({
            name: 'Credentials',
            credentials: {
                email: { label: 'Email', type: 'email' },
                password: { label: 'Password', type: 'password' },
            },
            async authorize(credentials) {
                if (!credentials?.email || !credentials?.password) {
                    return null;
                }

                try {
                    const res = await fetch(`${BASE_URL}/v1/auth/login`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            email: credentials.email,
                            password: credentials.password,
                        }),
                        credentials: 'include',
                    });

                    if (!res.ok) {
                        console.error('Auth failed with status:', res.status);
                        return null;
                    }

                    const userData = await res.json();

                    return {
                        id: userData.id.toString(),
                        email: userData.email,
                        name: userData.full_name || userData.username,
                        image: userData.image,
                        username: userData.username,
                        full_name: userData.full_name,
                        email_verified: userData.email_verified,
                        is_active: userData.is_active,
                    };
                } catch (error) {
                    console.error('Auth error:', error);
                    return null;
                }
            },
        }),
        // Tenant SSO (ADR-053): the partner's iframe entrypoint posts
        // a tenant-signed RS256 JWT to /embed; that page calls
        // signIn('tenant', ...) which lands here. We forward to the
        // FastAPI exchange, which verifies the tenant JWT and returns a
        // user record we hand back to NextAuth.
        CredentialsProvider({
            id: 'tenant',
            name: 'Tenant SSO',
            credentials: {
                tenant_slug: { type: 'text' },
                tenant_jwt: { type: 'text' },
            },
            async authorize(credentials) {
                if (!credentials?.tenant_slug || !credentials?.tenant_jwt) {
                    return null;
                }
                try {
                    const res = await fetch(`${BASE_URL}/v1/auth/tenant-exchange`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            tenant_slug: credentials.tenant_slug,
                            tenant_jwt: credentials.tenant_jwt,
                        }),
                    });
                    if (!res.ok) {
                        console.error('Tenant exchange failed:', res.status);
                        return null;
                    }
                    const data = await res.json();
                    return {
                        id: data.user_id.toString(),
                        email: data.email,
                        name: null,
                        username: null,
                        full_name: null,
                        email_verified: null,
                        is_active: true,
                    };
                } catch (error) {
                    console.error('Tenant SSO error:', error);
                    return null;
                }
            },
        }),
    ],
    callbacks: {
        // Add JWT callback to store user data in the token
        async jwt({ token, user }) {
            if (user) {
                token.id = user.id;
                token.username = user.username;
                token.full_name = user.full_name;
                token.email_verified = user.email_verified;
                token.is_active = user.is_active;
                // Add sub claim for compatibility with standard JWT
                token.sub = user.id;
            }
            return token;
        },
        // Update session callback to use token
        async session({ session, token }) {
            if (token) {
                session.user.id = token.id as string;
                session.user.username = token.username as string | null;
                session.user.full_name = token.full_name as string | null;
                session.user.email_verified = token.email_verified as
                    | string
                    | null;
                session.user.is_active = token.is_active as boolean;
            }
            return session;
        },
    },
    pages: {
        signIn: '/login',
    },
    session: {
        strategy: 'jwt' as const,
        maxAge: 30 * 24 * 60 * 60, // 30 days
    },
    jwt: {
        encode: async ({ token }: JWTEncodeParams) => {
            if (!token) return '';
            return await new jose.SignJWT(token as JWT)
                .setProtectedHeader({ alg: 'HS256' })
                .setIssuedAt()
                .setExpirationTime('30d')
                .sign(secret);
        },
        decode: async ({ token }: JWTDecodeParams) => {
            if (!token) return null;
            try {
                const { payload } = await jose.jwtVerify(token, secret, {
                    algorithms: ['HS256'],
                });
                return payload as JWT;
            } catch (error) {
                console.error('JWT decode error:', error);
                return null;
            }
        },
    },
    debug: process.env.NODE_ENV === 'development',
    secret: process.env.AUTH_SECRET,
    trustHost: true,
};

export const { handlers, signIn, signOut, auth } = NextAuth(authOptions);

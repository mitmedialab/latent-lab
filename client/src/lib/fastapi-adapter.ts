/**
 * NextAuth.js Custom Adapter for FastAPI Backend
 *
 * This adapter connects NextAuth.js to the FastAPI backend auth endpoints.
 * It maps NextAuth's operations to the existing FastAPI API calls.
 */
import { createHmac } from 'crypto';
import { BASE_URL } from '@/constants';
import type { Adapter } from 'next-auth/adapters';
import type {
    AdapterUser,
    AdapterAccount,
    AdapterSession,
} from 'next-auth/adapters';

// Add this at the top of the file
const LOGLEVEL = {
    DEBUG: 0,
    INFO: 1,
    WARN: 2,
    ERROR: 3,
};

// Set current log level (can be configured via env variable in production)
const CURRENT_LOGLEVEL = LOGLEVEL.INFO;

function log(level: number, ...args: any[]) {
    if (level >= CURRENT_LOGLEVEL) {
        const prefix =
            level === LOGLEVEL.DEBUG
                ? '[AUTH:DEBUG]'
                : level === LOGLEVEL.INFO
                  ? '[AUTH:INFO]'
                  : level === LOGLEVEL.WARN
                    ? '[AUTH:WARN]'
                    : '[AUTH:ERROR]';

        if (level === LOGLEVEL.ERROR) {
            console.error(prefix, ...args);
        } else if (level === LOGLEVEL.WARN) {
            console.warn(prefix, ...args);
        } else {
            console.log(prefix, ...args);
        }
    }
}

/**
 * Service-to-service header for the app server's internal-only auth routes
 * (`/users/{id}`, `/users/by-email/{email}`, `/oauth/callback`,
 * `/verification/request`). The value is the HMAC-SHA256 of a fixed purpose
 * string under the shared AUTH_SECRET — the same derivation as
 * `shared/auth/internal_token.py`, which the app server verifies with
 * `verify_internal_token`. This module runs on the Next.js server only
 * (`lib/auth.ts` → the NextAuth route handler), so `process.env.AUTH_SECRET`
 * is available and never reaches a browser bundle. Without the secret
 * nothing is sent: the app server then treats the call like any
 * unauthenticated client (401) rather than trusting a guessable value.
 */
const INTERNAL_HEADER_NAME = 'X-Latentlab-Internal';
const INTERNAL_TOKEN_PURPOSE = 'latentlab-internal-v1';

function internalServiceHeaders(): Record<string, string> {
    const secret = (process.env.AUTH_SECRET || '').trim();
    if (!secret || typeof createHmac !== 'function') return {};
    try {
        const token = createHmac('sha256', secret)
            .update(INTERNAL_TOKEN_PURPOSE)
            .digest('hex');
        return { [INTERNAL_HEADER_NAME]: token };
    } catch (error) {
        log(LOGLEVEL.WARN, 'Could not derive the internal service token:', error);
        return {};
    }
}

// Helper function to make API calls with improved error handling
async function fetchAPI(endpoint: string, options: RequestInit = {}) {
    const url = `${BASE_URL}/v1/auth${endpoint}`;
    const { headers: extraHeaders, ...rest } = options;
    const requestOptions: RequestInit = {
        credentials: 'include' as RequestCredentials,
        ...rest,
        // Headers merge (a caller's headers add to the defaults instead of
        // replacing them), with the internal service token on every call.
        headers: {
            'Content-Type': 'application/json',
            ...internalServiceHeaders(),
            ...((extraHeaders as Record<string, string> | undefined) ?? {}),
        },
    };

    try {
        const response = await fetch(url, requestOptions);

        if (!response.ok) {
            const errorText = await response.text();
            const error = new Error(
                `API error (${response.status}): ${errorText || response.statusText}`
            );
            // Add status property to error for specific handling
            (error as any).status = response.status;
            throw error;
        }

        // Some endpoints might return 204 No Content
        if (response.status === 204) {
            return null;
        }

        return await response.json();
    } catch (error) {
        // Add request context to error
        if (error instanceof Error) {
            error.message = `${error.message} (endpoint: ${endpoint})`;
        }
        throw error;
    }
}

export function FastAPIAdapter(): Adapter {
    return {
        // Create a new user - placeholder for OAuth flows
        async createUser(user) {
            // IMPORTANT: This method is only called during OAuth authentication flows
            // For standard username/password registration, users register directly with
            // the FastAPI backend, not through this adapter method

            log(
                LOGLEVEL.INFO,
                'createUser called for OAuth flow - not fully implemented'
            );
            log(LOGLEVEL.INFO, 'User details:', {
                email: user.email,
                name: user.name,
            });

            try {
                // PLACEHOLDER: In a full OAuth implementation, this would create a user with a random password
                // For standard authentication, you'll register through a separate form that posts directly to FastAPI

                // Since we're not implementing OAuth right now, we'll throw an error
                throw new Error('OAuth authentication not implemented');

                /*
                // Original OAuth implementation kept for reference:
                const randomPassword = Array(32)
                    .fill('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!@#$%^&*')
                    .map((x) => x[Math.floor(Math.random() * x.length)])
                    .join('');

                const userData = await fetchAPI('/register', {
                    method: 'POST',
                    body: JSON.stringify({
                        email: user.email,
                        password: randomPassword,
                        username: user.name,
                        full_name: user.name,
                    }),
                });

                return {
                    id: userData.id.toString(),
                    email: userData.email,
                    emailVerified: userData.email_verified,
                    name: userData.full_name || userData.username,
                    image: userData.image,
                };
                */
            } catch (error) {
                log(LOGLEVEL.ERROR, 'Error in createUser (OAuth flow):', error);
                throw error;
            }
        },

        // Get user by ID - map to /me endpoint when possible
        async getUser(id) {
            try {
                // Use the new direct endpoint to get user by ID
                const user = await fetchAPI(`/users/${id}`);

                log(LOGLEVEL.DEBUG, `Found user by ID ${id}:`, user.id);
                return {
                    id: user.id.toString(),
                    email: user.email,
                    emailVerified: user.email_verified,
                    name: user.full_name || user.username,
                    image: user.image,
                };
            } catch (error) {
                if (error instanceof Error && (error as any).status === 404) {
                    log(LOGLEVEL.INFO, `User with ID ${id} not found`);
                    return null;
                }
                log(
                    LOGLEVEL.ERROR,
                    `Error fetching user with ID ${id}:`,
                    error
                );
                throw error;
            }
        },

        // Get user by email - we don't have a direct endpoint, so use session if available
        async getUserByEmail(email) {
            try {
                // Use the new direct endpoint to get user by email
                const user = await fetchAPI(
                    `/users/by-email/${encodeURIComponent(email)}`
                );

                return {
                    id: user.id.toString(),
                    email: user.email,
                    emailVerified: user.email_verified,
                    name: user.full_name || user.username,
                    image: user.image,
                };
            } catch (error) {
                if (error instanceof Error && error.message.includes('404')) {
                    // User not found, return null as expected by NextAuth
                    return null;
                }
                // Log the error and rethrow for non-404 errors
                log(LOGLEVEL.ERROR, 'getUserByEmail error:', error);
                throw error;
            }
        },

        // Get user by OAuth account - not fully implemented yet
        async getUserByAccount({ providerAccountId, provider }) {
            try {
                // PLACEHOLDER: In a full implementation, this would call an endpoint like:
                // /auth/accounts/:provider/:providerAccountId

                // For now, we attempt to get the current user and check if they match
                // This is a limitation of the current API and will only work if the user is already logged in
                log(
                    LOGLEVEL.INFO,
                    `getUserByAccount called with provider: ${provider}, id: ${providerAccountId}`
                );

                // Return null as we don't have a proper implementation yet
                return null;
            } catch (error) {
                log(LOGLEVEL.ERROR, 'getUserByAccount error:', error);
                return null;
            }
        },

        // Update user - map to /me endpoint
        async updateUser(user) {
            try {
                const updatedUser = await fetchAPI('/me', {
                    method: 'PATCH',
                    body: JSON.stringify({
                        username: user.name,
                        full_name: user.name,
                        image: user.image,
                    }),
                });

                return {
                    id: updatedUser.id.toString(),
                    email: updatedUser.email,
                    emailVerified: updatedUser.email_verified,
                    name: updatedUser.full_name || updatedUser.username,
                    image: updatedUser.image,
                };
            } catch (error) {
                log(LOGLEVEL.ERROR, 'updateUser error:', error);
                throw error;
            }
        },

        // Delete user - map to /me endpoint
        async deleteUser(userId) {
            try {
                // In our implementation, users can only delete their own account
                // First, check if the user is the currently authenticated user
                const currentUser = await fetchAPI('/me');

                // Only proceed if this is the current user
                if (currentUser && currentUser.id.toString() === userId) {
                    await fetchAPI('/me', {
                        method: 'DELETE',
                    });
                    return;
                }

                throw new Error(
                    'Cannot delete user: Only the current user can delete their own account'
                );
            } catch (error) {
                log(LOGLEVEL.ERROR, 'deleteUser error:', error);
                // For NextAuth adapter compatibility, we need to gracefully return
                // even if there's an error (as per the adapter spec)
                return;
            }
        },

        // Link account - placeholder implementation
        async linkAccount(account) {
            try {
                // PLACEHOLDER: In a full implementation, this would link the OAuth account to the user
                log(LOGLEVEL.INFO, 'linkAccount called with:', {
                    provider: account.provider,
                    providerAccountId: account.providerAccountId,
                });

                // In a real implementation, you'd send the user's email along with the account data
                // Currently not fully implemented as we don't have access to the user's email here

                /*
                await fetchAPI('/oauth/callback', {
                    method: 'POST',
                    body: JSON.stringify({
                        email: '???', // Need to determine user email from somewhere else
                        provider: account.provider,
                        provider_account_id: account.providerAccountId,
                        provider_profile: {
                            id: account.providerAccountId,
                            access_token: account.access_token,
                            refresh_token: account.refresh_token,
                            expires_at: account.expires_at,
                            token_type: account.token_type,
                            scope: account.scope,
                            id_token: account.id_token,
                        },
                    }),
                });
                */

                // Return the account for NextAuth's knowledge
                return account;
            } catch (error) {
                log(LOGLEVEL.ERROR, 'linkAccount error:', error);
                throw error;
            }
        },

        // Unlink account - not implemented yet
        async unlinkAccount({ providerAccountId, provider }) {
            // PLACEHOLDER: This would call an endpoint like /auth/accounts/:provider/:id (DELETE)
            log(
                LOGLEVEL.INFO,
                `unlinkAccount called with provider: ${provider}, id: ${providerAccountId}`
            );
            log(LOGLEVEL.INFO, 'unlinkAccount not implemented in current API');

            // No endpoint available for unlinking accounts
            return;
        },

        // Create session - simplified for JWT strategy
        async createSession({ sessionToken, userId, expires }) {
            log(LOGLEVEL.INFO, 'Creating session for user ID:', userId);
            // With JWT strategy, we don't need to store session in backend
            // Just return the session for NextAuth's internal use
            return {
                sessionToken,
                userId,
                expires,
            };
        },

        // Get session and user - simplified for JWT strategy
        async getSessionAndUser(sessionToken) {
            try {
                // Get user info using JWT authentication
                const user = await fetchAPI('/me');

                if (!user) return null;

                log(LOGLEVEL.DEBUG, 'Got user for session:', user.id);

                // JWT expiration comes from the token itself
                // Here we fetch the expiration from the session info endpoint
                const sessionInfo = await fetchAPI('/session/info');

                return {
                    session: {
                        sessionToken,
                        userId: user.id.toString(),
                        expires: new Date(sessionInfo.expires_at),
                    },
                    user: {
                        id: user.id.toString(),
                        email: user.email,
                        emailVerified: user.email_verified,
                        name: user.full_name || user.username,
                        image: user.image,
                    },
                };
            } catch (error) {
                log(LOGLEVEL.ERROR, 'getSessionAndUser error:', error);
                return null;
            }
        },

        // Update session - simplified for JWT strategy
        async updateSession({ sessionToken }) {
            // With JWT mode, the session is managed by NextAuth
            return {
                sessionToken,
                userId: sessionToken, // Just a placeholder - with JWT, the user ID is in the token
                expires: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000),
            };
        },

        // Delete session - call logout endpoint for cleanup
        async deleteSession(sessionToken) {
            log(LOGLEVEL.INFO, 'Logging out user');
            // Call logout endpoint for API completeness
            await fetchAPI('/logout', {
                method: 'POST',
            });
        },

        // Create verification token - map to /verification/request
        async createVerificationToken({ identifier, expires, token }) {
            await fetchAPI('/verification/request', {
                method: 'POST',
                body: JSON.stringify({
                    email: identifier,
                }),
            });

            // Return token for NextAuth's knowledge
            return {
                identifier,
                token,
                expires,
            };
        },

        // Use verification token - map to /verification/verify
        async useVerificationToken({ identifier, token }) {
            await fetchAPI('/verification/verify', {
                method: 'POST',
                body: JSON.stringify({
                    email: identifier,
                    token,
                }),
            });

            // Return token for NextAuth's knowledge
            return {
                identifier,
                token,
                expires: new Date(),
            };
        },
    };
}

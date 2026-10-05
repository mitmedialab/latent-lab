'use client';

import { useEffect, useState } from 'react';
import { useSession } from 'next-auth/react';
import { BASE_URL } from '@/constants';

export interface TenantSession {
    isLoading: boolean;
    isTenantUser: boolean;
    tenantSlug: string | null;
    tenantExternalId: string | null;
}

/**
 * Resolve tenant context for the current session (ADR-053).
 *
 * Tenant claims live in the FastAPI-minted JWT (see
 * `app_server/api/v1/tenants/router.py:tenant_exchange`) but the
 * NextAuth client-side session callback doesn't forward arbitrary
 * claims by default. Reading `/v1/auth/me` is the server-authoritative
 * path: it joins the User row to its Tenant and returns slug +
 * external id when present, `null` otherwise.
 *
 * Used to:
 *   - suppress login / upload / public-site chrome inside an iframe
 *     embed (HomeApp).
 *   - render the tenant badge on /account.
 */
export function useTenantSession(): TenantSession {
    const { status } = useSession();
    const [tenantSlug, setTenantSlug] = useState<string | null>(null);
    const [tenantExternalId, setTenantExternalId] = useState<string | null>(null);
    const [isLoading, setIsLoading] = useState(false);

    useEffect(() => {
        if (status !== 'authenticated') {
            setTenantSlug(null);
            setTenantExternalId(null);
            return;
        }
        let cancelled = false;
        setIsLoading(true);
        (async () => {
            try {
                const r = await fetch(`${BASE_URL}/v1/auth/me`, {
                    credentials: 'include',
                });
                if (!r.ok) return;
                const data = await r.json();
                if (cancelled) return;
                setTenantSlug(data?.tenant_slug ?? null);
                setTenantExternalId(data?.tenant_external_id ?? null);
            } catch {
                // Best-effort — UI falls back to non-tenant rendering.
            } finally {
                if (!cancelled) setIsLoading(false);
            }
        })();
        return () => {
            cancelled = true;
        };
    }, [status]);

    return {
        isLoading,
        isTenantUser: tenantSlug != null,
        tenantSlug,
        tenantExternalId,
    };
}

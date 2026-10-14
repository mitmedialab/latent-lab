'use client';

import { useEffect, useState } from 'react';
import { useSession } from 'next-auth/react';

import { BASE_URL } from '@/constants';

/**
 * True when the signed-in user holds the admin role (GET /v1/auth/me).
 *
 * Publishing is admin-only: only admins may make a dataset public, so
 * the upload forms and homescreen tiles show the "public" controls to
 * admins alone. The server enforces the same rule
 * (shared/auth/roles.py), so a stale `false` here only hides a control.
 */
export function useIsAdmin(): boolean {
    const { status } = useSession();
    const [isAdmin, setIsAdmin] = useState(false);

    useEffect(() => {
        if (status !== 'authenticated') {
            setIsAdmin(false);
            return;
        }
        let cancelled = false;
        (async () => {
            try {
                const res = await fetch(`${BASE_URL}/v1/auth/me`, { credentials: 'include' });
                if (res.ok && !cancelled) {
                    const data = await res.json();
                    setIsAdmin(data?.role === 'admin');
                }
            } catch {
                /* non-admin or unauth — treat as user */
            }
        })();
        return () => {
            cancelled = true;
        };
    }, [status]);

    return isAdmin;
}

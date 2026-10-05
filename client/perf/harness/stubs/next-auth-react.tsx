import React from 'react';

// next-auth/react stand-in: always anonymous.
export function SessionProvider({ children }: { children: React.ReactNode }) {
    return <>{children}</>;
}

export function useSession() {
    return {
        data: null,
        status: 'unauthenticated' as const,
        update: async () => null,
    };
}

export async function signIn() {
    return { ok: false, error: 'perf harness', status: 401, url: null };
}

export async function signOut() {
    return undefined;
}

export async function getSession() {
    return null;
}

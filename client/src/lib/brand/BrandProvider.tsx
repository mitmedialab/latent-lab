'use client';

import { createContext, useContext } from 'react';

import { ACTIVE_BRAND, BrandSpec } from './registry';

/**
 * Brand context (ADR-074). The value is the build-time constant
 * `ACTIVE_BRAND`; the provider exists so components read it through a hook
 * (mockable in tests) rather than importing the module constant everywhere.
 */
const BrandContext = createContext<BrandSpec>(ACTIVE_BRAND);

export function BrandProvider({ children }: { children: React.ReactNode }) {
    return (
        <BrandContext.Provider value={ACTIVE_BRAND}>
            {children}
        </BrandContext.Provider>
    );
}

export function useBrand(): BrandSpec {
    return useContext(BrandContext);
}

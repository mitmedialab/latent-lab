'use client';

import { useSearchParams } from 'next/navigation';

// True when the URL carries `?kiosk=...`. Kiosk visitors must not be able
// to mutate the dataset, change its source, or tweak performance knobs, so
// affected components hide or disable the relevant UI when this returns true.
export function useKioskLockdown(): boolean {
    const searchParams = useSearchParams();
    return searchParams?.has('kiosk') ?? false;
}

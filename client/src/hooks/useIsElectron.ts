import { useMemo } from 'react';

export function useIsElectron(): boolean {
    return useMemo(() => {
        if (typeof window === 'undefined') return false;
        return !!window.electronAPI;
    }, []);
}

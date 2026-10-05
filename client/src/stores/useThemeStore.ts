import { create } from 'zustand';

import { ACTIVE_BRAND } from '@/lib/brand/registry';

type Theme = 'light' | 'dark';

interface ThemeState {
    theme: Theme;
    setTheme: (theme: Theme) => void;
    toggleTheme: () => void;
}

const applyTheme = (theme: Theme) => {
    if (typeof document !== 'undefined') {
        document.documentElement.setAttribute('data-theme', theme);
    }
};

const getInitialTheme = (): Theme => {
    // A theme-locked brand (filescape, the light-only glass brand) ignores any
    // stored preference; the pre-paint script in layout.tsx does the same.
    if (ACTIVE_BRAND.themeLocked) return ACTIVE_BRAND.defaultTheme;
    if (typeof window !== 'undefined') {
        // Kiosk sessions always default to light, regardless of kiosk mode and
        // independent of any saved preference. We do NOT persist this so a
        // user's own light/dark choice is restored outside kiosk mode.
        try {
            if (new URLSearchParams(window.location.search).has('kiosk')) {
                return 'light';
            }
        } catch (e) {
            /* ignore malformed URL */
        }
        const stored = localStorage.getItem('latentlab-theme');
        if (stored === 'light' || stored === 'dark') {
            return stored;
        }
    }
    // Brand default (ADR-074); the platform's is dark, so this is a no-op
    // for existing deployments. Must match the pre-paint script in layout.
    return ACTIVE_BRAND.defaultTheme;
};

export const useThemeStore = create<ThemeState>((set) => ({
    theme: getInitialTheme(),
    setTheme: (theme) => {
        if (ACTIVE_BRAND.themeLocked) return;
        applyTheme(theme);
        localStorage.setItem('latentlab-theme', theme);
        set({ theme });
    },
    toggleTheme: () => {
        if (ACTIVE_BRAND.themeLocked) return;
        set((state) => {
            const newTheme = state.theme === 'dark' ? 'light' : 'dark';
            applyTheme(newTheme);
            localStorage.setItem('latentlab-theme', newTheme);
            return { theme: newTheme };
        });
    },
}));

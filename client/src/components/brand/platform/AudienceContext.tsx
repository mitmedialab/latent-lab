import React, {
    createContext,
    useCallback,
    useContext,
    useEffect,
    useMemo,
    useState,
} from 'react';

export type Audience = 'human' | 'agent';
export type LLTheme = 'dark' | 'light';

interface LandingContextValue {
    audience: Audience;
    setAudience: (a: Audience) => void;
    theme: LLTheme;
    setTheme: (t: LLTheme) => void;
}

const LandingContext = createContext<LandingContextValue>({
    audience: 'human',
    setAudience: () => {},
    theme: 'dark',
    setTheme: () => {},
});

const AUDIENCE_KEY = 'll.audience';
const THEME_KEY = 'll.public.theme';

const isAudience = (v: unknown): v is Audience =>
    v === 'human' || v === 'agent';
const isTheme = (v: unknown): v is LLTheme => v === 'dark' || v === 'light';

interface ProviderProps {
    children: React.ReactNode;
}

export const LandingProvider: React.FC<ProviderProps> = ({ children }) => {
    const [audience, setAudienceState] = useState<Audience>('human');
    const [theme, setThemeState] = useState<LLTheme>('dark');

    useEffect(() => {
        try {
            const a = window.localStorage.getItem(AUDIENCE_KEY);
            if (isAudience(a)) setAudienceState(a);
            const t = window.localStorage.getItem(THEME_KEY);
            if (isTheme(t)) setThemeState(t);
        } catch {
            // localStorage may be unavailable (private mode, etc.) — defaults are fine.
        }
        // Hint from URL: ?as=agent forces agent mode for direct agent links.
        try {
            const url = new URL(window.location.href);
            const asParam = url.searchParams.get('as');
            if (isAudience(asParam)) setAudienceState(asParam);
        } catch {
            // ignored
        }
    }, []);

    const setAudience = useCallback((next: Audience) => {
        setAudienceState(next);
        try {
            window.localStorage.setItem(AUDIENCE_KEY, next);
        } catch {
            // ignored
        }
    }, []);

    const setTheme = useCallback((next: LLTheme) => {
        setThemeState(next);
        try {
            window.localStorage.setItem(THEME_KEY, next);
        } catch {
            // ignored
        }
    }, []);

    const value = useMemo(
        () => ({ audience, setAudience, theme, setTheme }),
        [audience, setAudience, theme, setTheme]
    );

    return (
        <LandingContext.Provider value={value}>
            {children}
        </LandingContext.Provider>
    );
};

export const useLanding = () => useContext(LandingContext);

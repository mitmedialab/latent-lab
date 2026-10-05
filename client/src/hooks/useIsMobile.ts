import { useEffect, useState } from 'react';
import { useIsElectron } from './useIsElectron';

const MOBILE_MAX_WIDTH = 1024;

interface MobileState {
    isMobile: boolean;
    isPortrait: boolean;
    isLandscape: boolean;
    isMobileLandscape: boolean;
}

export function useIsMobile(): MobileState {
    const isElectron = useIsElectron();

    const [state, setState] = useState<MobileState>({
        isMobile: false,
        isPortrait: false,
        isLandscape: true,
        isMobileLandscape: false,
    });

    useEffect(() => {
        if (isElectron) return;

        function check() {
            const hasTouch =
                'ontouchstart' in window || navigator.maxTouchPoints > 0;
            const isSmallScreen = window.innerWidth <= MOBILE_MAX_WIDTH;
            const isMobile = hasTouch && isSmallScreen;
            const isPortrait = window.innerHeight > window.innerWidth;
            const isLandscape = !isPortrait;

            setState({
                isMobile,
                isPortrait,
                isLandscape,
                isMobileLandscape: isMobile && isLandscape,
            });
        }

        check();
        window.addEventListener('resize', check);
        window.addEventListener('orientationchange', check);

        return () => {
            window.removeEventListener('resize', check);
            window.removeEventListener('orientationchange', check);
        };
    }, [isElectron]);

    return state;
}

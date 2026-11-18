import '@/styles/globals.css';
import '@/styles/tailwind.css';
import { NextAuthProvider } from '@/contexts/NextAuthProvider';
import { ModalProvider } from '@/contexts/ModalContext';
import { WebSocketProvider } from '@/contexts/WebSocketProvider';
import { Metadata, Viewport } from 'next';
import { ReactQueryDevtools } from '@tanstack/react-query-devtools';
import Providers from './providers';
import ThemeInitializer from '@/components/ThemeInitializer';
import PortraitOverlay from '@/components/PortraitOverlay';
import { ACTIVE_BRAND, ACTIVE_SURFACE } from '@/lib/brand/registry';
import { RUNTIME_CONFIG_PATH } from '@/lib/runtimeConfig';
import { BrandProvider } from '@/lib/brand/BrandProvider';

export const viewport: Viewport = {
    width: 'device-width',
    initialScale: 1,
    maximumScale: 1,
    userScalable: false,
};

export const metadata: Metadata = {
    title: ACTIVE_BRAND.displayName,
    description: `${ACTIVE_BRAND.displayName} — ${ACTIVE_BRAND.tagline}`,
    // Per-brand favicon (ADR-074). The platform omits this and keeps the
    // favicon.ico set in /public that Next picks up by convention.
    ...(ACTIVE_BRAND.favicon ? { icons: { icon: ACTIVE_BRAND.favicon } } : {}),
};

export default function RootLayout({
    children,
}: {
    children: React.ReactNode;
}) {
    return (
        <html
            lang="en"
            data-brand={ACTIVE_BRAND.slug}
            suppressHydrationWarning
        >
            <head>
                {/* Desktop app only: the service URLs the launcher resolved,
                    set on window before any bundle (lib/runtimeConfig.ts).
                    Blocking on purpose; never rendered on a web build. */}
                {ACTIVE_SURFACE === 'electron' && (
                    <script src={RUNTIME_CONFIG_PATH} />
                )}
                <link
                    rel="preconnect"
                    href="https://fonts.googleapis.com"
                />
                <link
                    rel="preconnect"
                    href="https://fonts.gstatic.com"
                    crossOrigin="anonymous"
                />
                <link
                    rel="stylesheet"
                    href={
                        ACTIVE_BRAND.fontsHref ||
                        'https://fonts.googleapis.com/css2?family=Geist:wght@300;400;500;600&family=Geist+Mono:wght@400;500&family=Instrument+Serif:ital@0;1&family=Cormorant+Garamond:wght@500;600&display=swap'
                    }
                />
                <script
                    dangerouslySetInnerHTML={{
                        __html: `(function(){try{${ACTIVE_BRAND.themeLocked ? `document.documentElement.setAttribute('data-theme','${ACTIVE_BRAND.defaultTheme}');return;` : ''}if(new URLSearchParams(window.location.search).has('kiosk')){document.documentElement.setAttribute('data-theme','light');return}var t=localStorage.getItem('latentlab-theme');if(t==='light'||t==='dark'){document.documentElement.setAttribute('data-theme',t)}else{document.documentElement.setAttribute('data-theme','${ACTIVE_BRAND.defaultTheme}')}}catch(e){}})()`,
                    }}
                />
            </head>
            <body>
                <ThemeInitializer />
                <PortraitOverlay />
                <BrandProvider>
                    <NextAuthProvider>
                        <ModalProvider>
                            <WebSocketProvider>
                                <Providers>
                                    {children}
                                    <ReactQueryDevtools initialIsOpen={false} />
                                </Providers>
                            </WebSocketProvider>
                        </ModalProvider>
                    </NextAuthProvider>
                </BrandProvider>
            </body>
        </html>
    );
}

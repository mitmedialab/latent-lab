const fs = require('fs');
const path = require('path');

// TMDB attribution (docs/third-party-terms.md): TMDB's terms want their logo
// beside the sentence "This product uses the TMDB API but is not endorsed or
// certified by TMDB." wherever TMDB data is shown. The logo file is TMDB's and
// is not redistributed in this repository; a Mirror deployment drops the
// official SVG (TMDB's logos & attribution page, unmodified) at
// public/brand/mirror/tmdb.svg and the client then shows it beside the
// sentence (components/brand/mirror/TmdbAttribution.tsx). Without the file the
// sentence is shown alone. Resolved here, at build time, so a missing file is a
// warning in the build log rather than a broken image on the page.
const TMDB_LOGO_FILE = path.join(
    __dirname,
    'public',
    'brand',
    'mirror',
    'tmdb.svg'
);
const TMDB_LOGO_URL = fs.existsSync(TMDB_LOGO_FILE)
    ? '/brand/mirror/tmdb.svg'
    : '';
if (!TMDB_LOGO_URL && process.env.NEXT_PUBLIC_LATENTLAB_APP === 'mirror') {
    console.warn(
        '[next.config] public/brand/mirror/tmdb.svg is missing: the Mirror client will show the TMDB ' +
            "notice without the logo TMDB's terms ask for (docs/third-party-terms.md)."
    );
}

// Response headers every route carries. The per-route frame-ancestors CSP
// (iframe SSO, ADR-053) stays in src/middleware.ts, which knows the path;
// these two are path-independent. No script-src CSP is set here.
const SECURITY_HEADERS = [
    // Browsers must not sniff a response into a type the server did not declare.
    { key: 'X-Content-Type-Options', value: 'nosniff' },
    // Full URL only to same-origin requests; the origin alone cross-site.
    { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
    reactStrictMode: true,
    output: 'standalone',
    // No `X-Powered-By: Next.js` on responses.
    poweredByHeader: false,
    env: {
        NEXT_PUBLIC_TMDB_LOGO: TMDB_LOGO_URL,
    },
    async headers() {
        return [{ source: '/:path*', headers: SECURITY_HEADERS }];
    },
    images: {
        remotePatterns: [
            {
                protocol: 'https',
                hostname: 'ipfs.io',
                port: '',
            },
            {
                protocol: 'https',
                hostname: 'oaidalleapiprodscus.blob.core.windows.net',
                port: '',
            },
            {
                protocol: 'https',
                hostname: 'storage.googleapis.com',
                port: '',
            },
        ],
    },
};

module.exports = nextConfig;

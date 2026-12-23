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

/**
 * Client-side branded-app registry (ADR-074).
 *
 * Mirrors the identity half of `shared/app_registry.py`. The deployment's
 * brand is a build-time constant (`NEXT_PUBLIC_LATENTLAB_APP`, inlined by
 * Next at `next build`) — the client is already built per deployment
 * (`NEXT_PUBLIC_API_URL` is baked the same way), so brand joins that set at
 * no new cost, and there is no per-request resolution or flash of the wrong
 * brand.
 *
 * This drives PRESENTATION only (name, tagline, default theme). Which
 * upload doors exist is the server's call: the upload page reads
 * `GET /v1/app` and renders exactly the tab set the server will accept.
 */

export type BrandSlug = 'platform' | 'mirror' | 'filescape';
export type ThemeName = 'light' | 'dark';

export interface BrandLink {
    name: string;
    /** Omitted when the handoff gives a name but no page to link to. */
    href?: string;
}

/**
 * Attribution shown in the in-app "about" dialog. Data only — every value
 * here is taken from the respective design handoff or the existing
 * platform copy; nothing is invented.
 */
export interface BrandAbout {
    /** Named contributors, in order. May be empty. */
    people: BrandLink[];
    /** The group/institution the project belongs to. */
    org: BrandLink;
    advisor?: BrandLink;
    /** Public project page, when one exists. */
    projectUrl?: string;
    /** Whether to say the product is built on the Latent Lab engine. */
    builtOnEngine: boolean;
}

export interface BrandSpec {
    slug: BrandSlug;
    /** Machine name (matches the server spec's `name`). */
    name: string;
    /** User-facing product name for chrome, titles and footers. */
    displayName: string;
    tagline: string;
    /** Brand default; users can still toggle, and we persist their choice. */
    defaultTheme: ThemeName;
    /**
     * Favicon under /public. Omitted for the platform, which keeps the
     * existing favicon.ico set that Next picks up by convention.
     */
    favicon?: string;
    /**
     * When true the brand ships one theme only: the toggle is hidden and a
     * stored preference is ignored, so `defaultTheme` always applies.
     */
    themeLocked?: boolean;
    /**
     * Google Fonts stylesheet URL for the brand's typefaces, loaded by the
     * root layout in place of the platform's. Omitted = platform fonts.
     */
    fontsHref?: string;
    about: BrandAbout;
}

const VIRAL_COMMS: BrandLink = {
    name: 'Viral Communications Group at the MIT Media Lab',
    href: 'https://www.media.mit.edu/groups/viral-communications/overview/',
};

export const BRAND_REGISTRY: Record<BrandSlug, BrandSpec> = {
    platform: {
        slug: 'platform',
        name: 'latentlab',
        displayName: 'Latent Lab',
        tagline: 'Explore the shape of your data.',
        // Dark is the pre-brand default, so the platform is unchanged.
        defaultTheme: 'dark',
        about: {
            people: [],
            org: VIRAL_COMMS,
            projectUrl: 'https://www.media.mit.edu/projects/latent-lab/',
            builtOnEngine: false,
        },
    },
    mirror: {
        slug: 'mirror',
        name: 'algorithmic-mirror',
        displayName: 'Algorithmic Mirror',
        tagline: 'See the reflection of your digital diet.',
        // The handoff is indigo/violet, dark only ("no warm greys").
        defaultTheme: 'dark',
        themeLocked: true,
        favicon: '/brand/mirror/favicon.svg',
        fontsHref:
            'https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Instrument+Sans:wght@400;500&family=JetBrains+Mono:wght@300;400&display=swap',
        // Institutions verbatim from the Mirror handoff.
        about: {
            people: [],
            org: {
                name: 'MIT Media Lab and the Oxford Internet Institute',
                href: VIRAL_COMMS.href,
            },
            builtOnEngine: true,
        },
    },
    filescape: {
        slug: 'filescape',
        name: 'filescape',
        displayName: 'filescape',
        tagline: 'A living map of everything you keep.',
        // The filescape design handoff's glass material is specified
        // light-only, so the theme is locked.
        defaultTheme: 'light',
        themeLocked: true,
        favicon: '/brand/filescape/favicon.svg',
        // The filescape handoff names no contributors; it is presented as
        // a product of the same group, built on the Latent Lab engine.
        about: {
            people: [],
            org: VIRAL_COMMS,
            builtOnEngine: true,
        },
    },
};

export const DEFAULT_BRAND_SLUG: BrandSlug = 'platform';

/** Resolve a slug string to a known brand, falling back to the platform. */
export function getBrand(slug: string | undefined | null): BrandSpec {
    const normalized = (slug ?? '').trim().toLowerCase();
    return normalized in BRAND_REGISTRY
        ? BRAND_REGISTRY[normalized as BrandSlug]
        : BRAND_REGISTRY[DEFAULT_BRAND_SLUG];
}

/**
 * The brand this build is. `NEXT_PUBLIC_*` is statically inlined, so this
 * is a constant in the client bundle and identical during SSR.
 */
export const ACTIVE_BRAND: BrandSpec = getBrand(
    process.env.NEXT_PUBLIC_LATENTLAB_APP,
);

/**
 * The surface this build targets: `web` (Docker image) or `electron` (the
 * DMG, exported by electron-app/scripts/build-client.sh). Mirrors the
 * server's LATENTLAB_SURFACE. Presentation only — the server is
 * authoritative for what a surface may do.
 */
export type SurfaceName = 'web' | 'electron';
export const ACTIVE_SURFACE: SurfaceName =
    (process.env.NEXT_PUBLIC_LATENTLAB_SURFACE || 'web').trim().toLowerCase() === 'electron'
        ? 'electron'
        : 'web';

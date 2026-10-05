import type { PlatformKey } from '@/lib/brand/mirror/cloud';

/**
 * Neutral platform markers: one plain geometric shape per platform, drawn in
 * the Mirror ink. They tell the rows apart and nothing more — they are
 * deliberately not the platforms' logos or colours; the name beside each
 * marker is what identifies the platform.
 */
export default function PlatformGlyph({ id, size = 22 }: { id: PlatformKey; size?: number }) {
    const p = {
        width: size,
        height: size,
        viewBox: '0 0 22 22',
        fill: 'none',
        stroke: 'var(--am-ink)',
        strokeWidth: 1.6,
        strokeLinejoin: 'round',
    } as const;
    if (id === 'tiktok') {
        return (
            <svg {...p} aria-hidden>
                <path d="M11 3.5 L18.5 11 L11 18.5 L3.5 11 Z" />
            </svg>
        );
    }
    if (id === 'youtube') {
        return (
            <svg {...p} aria-hidden>
                <circle cx="11" cy="11" r="7.2" />
            </svg>
        );
    }
    return (
        <svg {...p} aria-hidden>
            <rect x="4" y="4" width="14" height="14" rx="2.2" />
        </svg>
    );
}

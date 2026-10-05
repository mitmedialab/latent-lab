import type { PlatformKey } from '@/lib/brand/mirror/cloud';

/** Platform glyphs from the handoff (brand glyphs carry recognition). */
export default function PlatformGlyph({ id, size = 22 }: { id: PlatformKey; size?: number }) {
    const p = { width: size, height: size, viewBox: '0 0 22 22' } as const;
    if (id === 'tiktok') {
        return (
            <svg {...p} aria-hidden>
                <g transform="translate(0.7 0.7)">
                    <path d="M14 3 V12 A4 4 0 1 1 10 8" fill="none" stroke="#25f4ee" strokeWidth="1.7" strokeLinecap="round" />
                </g>
                <g transform="translate(-0.7 -0.7)">
                    <path d="M14 3 V12 A4 4 0 1 1 10 8" fill="none" stroke="#ff0050" strokeWidth="1.7" strokeLinecap="round" />
                </g>
                <path d="M14 3 V12 A4 4 0 1 1 10 8" fill="none" stroke="var(--am-ink)" strokeWidth="1.7" strokeLinecap="round" />
                <path d="M14 3 Q 15 6 18 6" fill="none" stroke="var(--am-ink)" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
        );
    }
    if (id === 'youtube') {
        return (
            <svg {...p} aria-hidden>
                <rect x="2" y="5" width="18" height="12" rx="3.2" fill="#ff0033" />
                <path d="M9.5 8 L14.5 11 L9.5 14 Z" fill="#fff" />
            </svg>
        );
    }
    return (
        <svg {...p} aria-hidden>
            <path d="M7 3 H9.6 L13.4 14 V3 H16 V19 H13.4 L9.6 8 V19 H7 Z" fill="#e50914" />
        </svg>
    );
}

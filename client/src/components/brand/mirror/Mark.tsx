import { useId } from 'react';

import { PLATFORMS } from '@/lib/brand/mirror/cloud';

/**
 * Algorithmic Mirror brand mark (ADR-074) — the handoff's ornate scrying
 * mirror: three nested scalloped ovals, a dark gradient interior with two
 * faint ellipses and three platform-coloured dots, a violet glow, and a
 * small specular highlight. Strokes use currentColor so it reads on any
 * ground; the interior and glow are brand signatures and stay fixed.
 */

function scallopedOvalPath(rx: number, ry: number, bumps: number, depth: number): string {
    const N = bumps * 12;
    let d = '';
    for (let i = 0; i <= N; i++) {
        const t = (i / N) * Math.PI * 2;
        const w = 1 + depth * Math.cos(bumps * t);
        d += (i === 0 ? 'M ' : ' L ') + (Math.cos(t) * rx * w).toFixed(2) + ' ' + (Math.sin(t) * ry * w).toFixed(2);
    }
    return d + ' Z';
}

const OUTER = scallopedOvalPath(32, 40, 14, 0.08);
const INNER = scallopedOvalPath(28, 36, 14, 0.05);
const RIM = scallopedOvalPath(24, 32, 14, 0.025);

export default function Mark({
    size = 32,
    glow = 'var(--am-violet)',
    animate = false,
    className,
}: {
    size?: number;
    glow?: string;
    animate?: boolean;
    className?: string;
}) {
    const id = useId();
    return (
        <svg
            width={size}
            height={size * 1.1}
            viewBox="-50 -55 100 110"
            style={{ overflow: 'visible', color: 'var(--am-ink)' }}
            className={className}
            aria-hidden
        >
            <defs>
                <radialGradient id={`am-g-${id}`}>
                    <stop offset="0%" stopColor={glow} stopOpacity="0.35" />
                    <stop offset="60%" stopColor={glow} stopOpacity="0.06" />
                    <stop offset="100%" stopColor={glow} stopOpacity="0" />
                </radialGradient>
                <radialGradient id={`am-int-${id}`} cx="0.4" cy="0.35">
                    <stop offset="0%" stopColor="var(--am-bg-warm)" />
                    <stop offset="100%" stopColor="var(--am-bg-deep)" />
                </radialGradient>
                <clipPath id={`am-clip-${id}`}>
                    <path d={RIM} />
                </clipPath>
            </defs>
            <ellipse rx="46" ry="54" fill={`url(#am-g-${id})`} />
            <g className={animate ? 'am-breathe' : undefined}>
                <path d={OUTER} fill="none" stroke="currentColor" strokeWidth="1.1" opacity="0.9" />
                <path d={INNER} fill="none" stroke="currentColor" strokeWidth="0.8" opacity="0.55" />
                <path d={RIM} fill={`url(#am-int-${id})`} stroke="currentColor" strokeWidth="1.1" />
                <g clipPath={`url(#am-clip-${id})`}>
                    <ellipse cx="-3" cy="-4" rx="18" ry="14" fill="none" stroke={glow} strokeWidth="0.5" opacity="0.5" />
                    <ellipse cx="4" cy="6" rx="14" ry="10" fill="none" stroke="currentColor" strokeWidth="0.5" opacity="0.35" />
                    <circle cx="-6" cy="-8" r="1" fill={PLATFORMS.tiktok.dot} />
                    <circle cx="4" cy="2" r="1" fill={PLATFORMS.youtube.dot} opacity="0.85" />
                    <circle cx="-2" cy="10" r="0.9" fill={PLATFORMS.netflix.dot} opacity="0.85" />
                    <circle cx="10" cy="-2" r="0.8" fill="currentColor" opacity="0.5" />
                </g>
                <ellipse cx="-10" cy="-22" rx="6" ry="3" fill="currentColor" opacity="0.18" transform="rotate(-30 -10 -22)" />
            </g>
        </svg>
    );
}

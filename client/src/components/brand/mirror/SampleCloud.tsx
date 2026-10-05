'use client';

import { useMemo } from 'react';

import {
    SAMPLE_CLUSTERS,
    buildCloud,
    bucketCloud,
    contourPaths,
    densityGrid,
    type CloudCluster,
} from '@/lib/brand/mirror/cloud';

/**
 * The handoff's sample map as an illustration: KDE contours over the whole
 * cloud, one dot per video coloured by platform, lowercase cluster phrases.
 * Seeded, so it is stable across renders. Used dimmed behind the landing
 * headline; the real map is drawn by the engine.
 */
export default function SampleCloud({
    clusters = SAMPLE_CLUSTERS,
    w = 920,
    h = 650,
    labelMin = 0,
    labelOpacity = 1,
    dimOpacity = 0.3,
    seed = 12,
    className,
}: {
    clusters?: CloudCluster[];
    w?: number;
    h?: number;
    /** Only clusters with at least this many dots get a label. */
    labelMin?: number;
    labelOpacity?: number;
    dimOpacity?: number;
    seed?: number;
    className?: string;
}) {
    const pts = useMemo(() => buildCloud(clusters, { seed, spread: 1.35, halo: 240, w, h }), [clusters, seed, w, h]);
    const contours = useMemo(() => contourPaths(densityGrid(pts, w, h, 6, 20)), [pts, w, h]);
    const buckets = useMemo(() => bucketCloud(pts, { dimOpacity }), [pts, dimOpacity]);
    return (
        <svg className={className} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="xMidYMid slice" aria-hidden>
            {contours.map((d, i) => (
                <path key={i} d={d} fill="none" stroke="var(--am-ink)" strokeWidth="0.7" opacity={0.1 + i * 0.018} strokeLinecap="round" />
            ))}
            {buckets.map((b) => (
                <path key={b.key} d={b.d} fill={b.fill} opacity={b.opacity} />
            ))}
            {clusters
                .filter((c) => c.label && c.n >= labelMin)
                .map((c) => (
                    <text
                        key={c.id}
                        x={c.cx}
                        y={c.cy + 4}
                        textAnchor="middle"
                        fontFamily="var(--am-sans)"
                        fontSize={c.n > 200 ? 15 : c.n > 90 ? 13 : 11}
                        fill="var(--am-ink)"
                        stroke="var(--am-bg-deep)"
                        strokeWidth="3.6"
                        paintOrder="stroke"
                        strokeLinejoin="round"
                        opacity={labelOpacity * (c.dormant ? 0.7 : 1)}
                    >
                        {c.label}
                    </text>
                ))}
        </svg>
    );
}

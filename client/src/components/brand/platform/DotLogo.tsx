'use client';

import Image from 'next/image';

import icon from './assets/latent-lab-icon.png';
import { useLanding } from './AudienceContext';

/**
 * The logo glyph (design handoff v2 §6): the raster icon, white on
 * transparent, inverted in light mode. 24 px in the nav wordmark, 22 px in
 * the contact card, 18 px in the demos' tool rail.
 */
export default function DotLogo({ size = 22 }: { size?: number }) {
    const { theme } = useLanding();
    return (
        <Image
            src={icon}
            alt=""
            width={size}
            height={size}
            style={{ display: 'block', width: size, height: size, filter: theme === 'light' ? 'invert(1)' : 'none', opacity: 0.96 }}
        />
    );
}

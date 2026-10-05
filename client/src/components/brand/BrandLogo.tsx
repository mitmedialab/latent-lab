'use client';

import Image, { type StaticImageData } from 'next/image';

import Mark from '@/components/brand/mirror/Mark';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

/**
 * Brand-switched logo for the app chrome (ADR-074).
 *
 * The platform keeps exactly the raster it passes in (`platformSrc`), so
 * nothing changes for it. Mirror draws its scrying-mirror mark; filescape
 * its monochrome glyph. Sized by the caller, like the <Image> it replaces.
 */
export default function BrandLogo({
    size,
    className,
    platformSrc,
    style,
}: {
    size: number;
    className?: string;
    platformSrc: StaticImageData;
    style?: React.CSSProperties;
}) {
    if (ACTIVE_BRAND.slug === 'mirror') {
        return (
            <span className={className} style={{ display: 'inline-flex', ...style }}>
                <Mark size={size * 0.85} />
            </span>
        );
    }
    if (ACTIVE_BRAND.slug === 'filescape') {
        return (
            <img
                src="/brand/filescape/glyph.svg"
                alt={`${ACTIVE_BRAND.displayName} Logo`}
                width={size}
                height={size}
                className={className}
                style={style}
            />
        );
    }
    return (
        <Image
            src={platformSrc}
            alt={`${ACTIVE_BRAND.displayName} Logo`}
            width={size}
            height={size}
            className={className}
            style={style}
        />
    );
}

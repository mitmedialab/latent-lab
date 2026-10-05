import React from 'react';

export type StaticImageData = { src: string; width?: number; height?: number };

// next/image stand-in: a plain <img>. Next-only props are dropped.
export default function Image({
    src,
    alt,
    fill: _fill,
    priority: _priority,
    unoptimized: _unoptimized,
    quality: _quality,
    placeholder: _placeholder,
    sizes: _sizes,
    ...rest
}: any) {
    const url = typeof src === 'string' ? src : (src?.src ?? '');
    return <img src={url} alt={alt ?? ''} {...rest} />;
}

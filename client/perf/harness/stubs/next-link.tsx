import React from 'react';

// next/link stand-in: a plain anchor. Next-only props are dropped.
export default function Link({
    href,
    children,
    prefetch: _prefetch,
    scroll: _scroll,
    replace: _replace,
    legacyBehavior: _legacy,
    ...rest
}: any) {
    const url = typeof href === 'string' ? href : (href?.pathname ?? '#');
    return (
        <a href={url} {...rest}>
            {children}
        </a>
    );
}

import React from 'react';

import { MIRROR_ABOUT } from '@/lib/brand/mirror/about';

import styles from './TmdbAttribution.module.css';

/**
 * The attribution TMDB's API terms require wherever TMDB-sourced data is shown
 * (docs/third-party-terms.md): the sentence, with TMDB's logo beside it.
 *
 * The logo file is TMDB's and is not redistributed in this repository.
 * `next.config.js` sets `NEXT_PUBLIC_TMDB_LOGO` to its URL only when a
 * deployment has placed the official, unmodified SVG at
 * `public/brand/mirror/tmdb.svg`; until then the sentence is shown alone and
 * nothing on the page is broken. Read at render time so tests can stub it.
 */
export default function TmdbAttribution({ className }: { className?: string }) {
    const logo = process.env.NEXT_PUBLIC_TMDB_LOGO;
    return (
        <span
            className={className ? `${styles.wrap} ${className}` : styles.wrap}
            data-testid="tmdb-attribution"
        >
            {logo ? (
                // A plain <img>: the asset is a static SVG under /public that
                // may not exist at build time, so it cannot be a static import,
                // and next/image has nothing to optimise in an SVG.
                <img className={styles.logo} src={logo} alt="TMDB" />
            ) : null}
            <span>{MIRROR_ABOUT.tmdbNotice}</span>
        </span>
    );
}

// @vitest-environment jsdom
/**
 * TMDB's API terms want their logo beside the attribution sentence wherever
 * TMDB data is shown (docs/third-party-terms.md). The logo file is TMDB's and
 * is not in the repository: next.config.js exposes its URL only when a
 * deployment ships it, so the component shows the sentence alone until then.
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

import TmdbAttribution from '../TmdbAttribution';
import { MIRROR_ABOUT } from '@/lib/brand/mirror/about';

afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
});

describe('TmdbAttribution', () => {
    it('shows the required sentence alone while the logo is not shipped', () => {
        vi.stubEnv('NEXT_PUBLIC_TMDB_LOGO', '');
        render(<TmdbAttribution />);
        expect(screen.getByText(MIRROR_ABOUT.tmdbNotice)).toBeInTheDocument();
        expect(screen.queryByRole('img')).toBeNull();
    });

    it('draws the logo beside the sentence once the deployment ships the file', () => {
        vi.stubEnv('NEXT_PUBLIC_TMDB_LOGO', '/brand/mirror/tmdb.svg');
        render(<TmdbAttribution className="extra" />);
        const img = screen.getByRole('img', { name: 'TMDB' });
        expect(img).toHaveAttribute('src', '/brand/mirror/tmdb.svg');
        expect(screen.getByText(MIRROR_ABOUT.tmdbNotice)).toBeInTheDocument();
        expect(screen.getByTestId('tmdb-attribution').className).toContain(
            'extra'
        );
    });
});

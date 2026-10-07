import { afterEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

// Vitest resolves static image imports to plain URL strings, which next/image
// rejects for lack of width/height; render a bare <img> instead.
vi.mock('next/image', () => ({
    default: ({ src, alt, className }: { src: string | { src: string }; alt: string; className?: string }) =>
        React.createElement('img', { src: typeof src === 'string' ? src : src.src, alt, className }),
}));

import PlatformLanding from '../Landing';
import {
    CONTACT_EMAIL,
    PARTNERS,
    PUBLICATIONS,
    RESOURCES,
    SOCIAL,
    USE_CASES,
} from '@/lib/brand/platform/landing';

describe('platform landing', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('carries the brand and the tagline the smoke test looks for', () => {
        render(<PlatformLanding />);
        expect(screen.getAllByRole('heading', { name: 'Latent Lab' }).length).toBeGreaterThan(0);
        expect(screen.getByText(/Knowledge exploration powered by artificial intelligence/)).toBeTruthy();
    });

    it('every contact action is the team mailbox, and no personal address appears', () => {
        const { container } = render(<PlatformLanding />);
        const mailtos = Array.from(container.querySelectorAll('a[href^="mailto:"]')).map(
            (a) => a.getAttribute('href'),
        );
        expect(mailtos.length).toBeGreaterThanOrEqual(USE_CASES.length + 2); // use-case CTAs, footer icon, footer line
        expect(new Set(mailtos)).toEqual(new Set([`mailto:${CONTACT_EMAIL}`]));
        expect(CONTACT_EMAIL).toBe('viral-grads@media.mit.edu');
        // The original page carried an individual's address and an older
        // product mailbox; the port carries only the group's.
        expect(container.innerHTML).not.toMatch(/@mit\.edu/);
        expect(container.innerHTML).not.toMatch(/latentlab\.ai/);
    });

    it('"Start Exploring" opens the app on a landscape viewport', () => {
        const assign = vi.fn();
        const original = window.location;
        // jsdom's location is not writable; swap in a stub for the click.
        Object.defineProperty(window, 'location', { configurable: true, value: { ...original, href: '' } });
        Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 });
        Object.defineProperty(window, 'innerHeight', { configurable: true, value: 800 });
        render(<PlatformLanding />);
        fireEvent.click(screen.getByRole('button', { name: /Start Exploring/ }));
        expect(window.location.href).toBe('/app');
        Object.defineProperty(window, 'location', { configurable: true, value: original });
        void assign;
    });

    it('warns on a small portrait screen and still lets the visitor through', () => {
        const original = window.location;
        Object.defineProperty(window, 'location', { configurable: true, value: { ...original, href: '' } });
        Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 });
        Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 });
        render(<PlatformLanding />);
        fireEvent.click(screen.getByRole('button', { name: /Start Exploring/ }));
        expect(window.location.href).toBe('');
        expect(screen.getByRole('dialog')).toBeTruthy();
        fireEvent.click(screen.getByRole('button', { name: /Continue Anyway/ }));
        expect(window.location.href).toBe('/app');
        Object.defineProperty(window, 'location', { configurable: true, value: original });
    });

    it('shows each consortium member once with a name, and loops the strip', () => {
        const { container } = render(<PlatformLanding />);
        const strip = container.querySelector('[aria-label="Media Lab consortium members"]')!;
        const named = strip.querySelectorAll('img[alt$=" logo"]');
        expect(Array.from(named).map((img) => img.getAttribute('alt'))).toEqual(
            PARTNERS.map((p) => `${p.name} logo`),
        );
        // The second copy of the strip is decorative (empty alt) so screen
        // readers hear each member once.
        expect(strip.querySelectorAll('img[alt=""]')).toHaveLength(PARTNERS.length);
    });

    it('publications and resources open in a new tab with noopener', () => {
        render(<PlatformLanding />);
        for (const item of [...PUBLICATIONS, ...RESOURCES]) {
            const link = screen.getByRole('link', { name: item.title });
            expect(link).toHaveAttribute('href', item.href);
            expect(link).toHaveAttribute('target', '_blank');
            expect(link.getAttribute('rel')).toContain('noopener');
        }
    });

    it('links the X and LinkedIn accounts and the institution pages', () => {
        const { container } = render(<PlatformLanding />);
        expect(screen.getByRole('link', { name: SOCIAL.x.handle })).toHaveAttribute('href', 'https://x.com/LatentLab');
        expect(screen.getByRole('link', { name: 'Latent Lab on X' })).toHaveAttribute('href', 'https://x.com/LatentLab');
        expect(screen.getByRole('link', { name: 'LinkedIn' })).toHaveAttribute('href', SOCIAL.linkedin.href);
        expect(screen.getByAltText('MIT Media Lab')).toBeTruthy();
        expect(screen.getByAltText('Viral Communications Group')).toBeTruthy();
        // No analytics: the original page called a hosted tracker on every CTA.
        expect(container.innerHTML).not.toMatch(/vercel/i);
    });

    it('plays the product recordings as muted looping video with poster frames', () => {
        const { container } = render(<PlatformLanding />);
        const videos = Array.from(container.querySelectorAll('video'));
        expect(videos).toHaveLength(USE_CASES.length + 1); // + the hero background
        for (const v of videos) {
            expect(v.muted || v.hasAttribute('muted') || v.defaultMuted).toBe(true);
            expect(v.hasAttribute('loop')).toBe(true);
            expect(v.getAttribute('poster')).toMatch(/^\/brand\/platform\/.+\.jpg$/);
            expect(v.getAttribute('src')).toMatch(/^\/brand\/platform\/.+\.mp4$/);
        }
    });
});

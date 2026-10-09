import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

// Vitest resolves static image imports to plain URL strings, which next/image
// rejects for lack of width/height; render a bare <img> instead.
vi.mock('next/image', () => ({
    default: ({ src, alt, className, style }: { src: string | { src: string }; alt: string; className?: string; style?: React.CSSProperties }) =>
        React.createElement('img', { src: typeof src === 'string' ? src : src.src, alt, className, style }),
}));

import PlatformLanding from '../Landing';
import { CONTACT_EMAIL, HERO, INVESTIGATIONS, LEARN, PARTNERS, PUBLICATIONS, SOCIAL } from '@/lib/brand/platform/landing';

describe('platform landing', () => {
    beforeEach(() => {
        window.localStorage.clear();
    });
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('carries the brand, the v2 hero statement and the gradient on "Negative Space" only', () => {
        const { container } = render(<PlatformLanding />);
        // The smoke test greps the HTML for the display name.
        expect(container.textContent).toContain('Latent Lab');
        const h1 = container.querySelector('h1')!;
        expect(h1.textContent).toBe(`${HERO.h1Line1}${HERO.h1Line2Prefix}${HERO.h1Gradient}`);
        expect(h1.querySelector('br')).toBeTruthy();
        const gradient = h1.querySelector('span');
        expect(gradient?.textContent).toBe('Negative Space');
        expect(h1.textContent?.trim().endsWith('.')).toBe(false);
        expect(screen.getByText(HERO.lead)).toBeTruthy();
        expect(screen.getByText(HERO.version)).toBeTruthy();
    });

    it('uses no italics anywhere on the page', () => {
        const { container } = render(<PlatformLanding />);
        expect(container.querySelectorAll('em, i')).toHaveLength(0);
        expect(container.innerHTML).not.toMatch(/italicAccent/);
    });

    it('every contact action is the group mailbox; no individual, no old product mailbox, no other deployment', () => {
        const { container } = render(<PlatformLanding />);
        const mailtos = Array.from(container.querySelectorAll('a[href^="mailto:"]')).map((a) => a.getAttribute('href'));
        expect(mailtos.length).toBeGreaterThanOrEqual(INVESTIGATIONS.length + 3); // bands, nav CTA, Join CTA, footer, card
        expect(new Set(mailtos)).toEqual(new Set([`mailto:${CONTACT_EMAIL}`]));
        expect(CONTACT_EMAIL).toBe('viral-grads@media.mit.edu');
        expect(container.innerHTML).not.toMatch(/@mit\.edu/);
        expect(container.innerHTML).not.toMatch(/latentlab\.ai/);
        // The only media.mit.edu links are the public group and project pages —
        // never a deployment host.
        const mitLinks = Array.from(container.querySelectorAll('a[href^="http"][href*="media.mit.edu"]')).map((a) => a.getAttribute('href')!);
        expect(mitLinks.length).toBeGreaterThan(0);
        for (const href of mitLinks) expect(href).toMatch(/^https:\/\/www\.media\.mit\.edu(\/|$)/);
        expect(container.innerHTML).not.toMatch(/analytics/i);
    });

    it('shows the three investigations with their v2 titles as live engine views, not recordings', () => {
        const { container } = render(<PlatformLanding />);
        for (const inv of INVESTIGATIONS) {
            expect(screen.getByRole('heading', { name: inv.title })).toBeTruthy();
            expect(screen.getByText(inv.body)).toBeTruthy();
        }
        expect(INVESTIGATIONS.map((i) => i.title)).toEqual(['Information Overlays', 'Data Evolution', 'White Space Exploration']);
        expect(container.querySelectorAll('video')).toHaveLength(0);
        for (const caption of ['MultiDataset · engine view', 'LandscapeEvolution · engine view', 'IdeaSynthesis · engine view']) {
            expect(screen.getByRole('img', { name: caption })).toBeTruthy();
        }
        // Each demo carries the app chrome: dataset badge, chat input, legend, year slider.
        expect(screen.getAllByText('MIT Media Lab Projects').length).toBeGreaterThanOrEqual(3);
        expect(screen.getAllByText('What ideas are you looking for?')).toHaveLength(3); // the synthesis demo types its query later in the loop
        expect(screen.getAllByText('Color by')).toHaveLength(3);
    });

    it('the Agent switch reveals the MCP band for this deployment, never a fixed host', () => {
        const { container } = render(<PlatformLanding />);
        const panel = container.querySelector('#audience-panel-agent')!;
        expect(panel.className).toMatch(/agentPanelHidden/);
        fireEvent.click(screen.getByRole('tab', { name: /Agent/ }));
        expect(panel.className).not.toMatch(/agentPanelHidden/);
        expect(screen.getByRole('link', { name: /Get MCP key/ })).toHaveAttribute('href', '/device');
        const config = within(panel as HTMLElement).getByText(/mcpServers/).textContent!;
        expect(config).toContain(`"LATENTLAB_API_URL": "${window.location.origin}/api"`);
        expect(window.localStorage.getItem('ll.audience')).toBe('agent');
        fireEvent.click(screen.getByRole('tab', { name: /Human/ }));
        for (const link of screen.getAllByRole('link', { name: /Contact us/ })) {
            expect(link).toHaveAttribute('href', `mailto:${CONTACT_EMAIL}`);
        }
    });

    it('the theme toggle flips the token scope and persists', () => {
        const { container } = render(<PlatformLanding />);
        const root = container.querySelector('.llRoot')!;
        expect(root.getAttribute('data-ll-theme')).toBe('dark');
        fireEvent.click(screen.getByRole('button', { name: 'light', pressed: false }));
        expect(root.getAttribute('data-ll-theme')).toBe('light');
        expect(window.localStorage.getItem('ll.public.theme')).toBe('light');
    });

    it('shows each consortium member by name and the institution logos', () => {
        render(<PlatformLanding />);
        const strip = screen.getByRole('region', { name: 'Partners and sponsors' });
        expect(within(strip).getAllByRole('img').map((img) => img.getAttribute('alt'))).toEqual(PARTNERS.map((p) => p.name));
        expect(screen.getByAltText('Viral Communications')).toBeTruthy();
        expect(screen.getByAltText('MIT Media Lab')).toBeTruthy();
    });

    it('publications, resources and socials open in a new tab with noopener', () => {
        render(<PlatformLanding />);
        for (const item of [...PUBLICATIONS, ...LEARN]) {
            const link = screen.getByRole('link', { name: new RegExp(item.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) });
            expect(link).toHaveAttribute('href', item.href);
            expect(link).toHaveAttribute('target', '_blank');
            expect(link.getAttribute('rel')).toContain('noopener');
        }
        expect(screen.getByRole('link', { name: `X · ${SOCIAL.x.handle}` })).toHaveAttribute('href', 'https://x.com/LatentLab');
    });
});

import { describe, expect, it, vi } from 'vitest';
import React from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';

import MirrorUpload from '../Upload';

/** The declarations of the first `.<name> { … }` rule, comments stripped. */
function rule(file: string, name: string): string {
    const css = readFileSync(resolve(__dirname, '..', file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    return css.match(new RegExp(`\\.${name}\\s*\\{([^}]*)\\}`))?.[1] ?? '';
}

// The app shell keeps `body { overflow: hidden }` (globals.css) for the
// full-screen map, so a screen that grows past the viewport is clipped with
// no way to scroll — on a laptop that cut the upload footer (and its
// "Explore" button) off the bottom. Each screen therefore scrolls itself.
describe('mirror screens fit the viewport', () => {
    it('upload is its own scroll container, footer right under the content', () => {
        const screenRule = rule('Upload.module.css', 'screen');
        expect(screenRule).toMatch(/\n\s*height:\s*100vh;/);
        expect(screenRule).toMatch(/overflow-y:\s*auto;/);
        expect(screenRule).not.toMatch(/min-height/);
        expect(screenRule).toMatch(/box-sizing:\s*border-box;/);
    });

    it('landing is its own scroll container', () => {
        const page = rule('Landing.module.css', 'page');
        expect(page).toMatch(/\n\s*height:\s*100vh;/);
        expect(page).toMatch(/overflow-y:\s*auto;/);
        expect(page).not.toMatch(/min-height/);
        expect(page).toMatch(/box-sizing:\s*border-box;/);
    });

    it('brings the export how-to into view when it opens', () => {
        const scrollIntoView = vi.fn();
        const original = Element.prototype.scrollIntoView;
        Element.prototype.scrollIntoView = scrollIntoView;
        render(<MirrorUpload onSocialMediaFileDrop={() => () => {}} onProceed={() => {}} />);
        expect(scrollIntoView).not.toHaveBeenCalled();

        fireEvent.click(screen.getByRole('button', { name: 'How to request your export' }));
        expect(scrollIntoView).toHaveBeenCalledTimes(1);
        expect(scrollIntoView.mock.contexts[0]).toBe(screen.getByRole('link', { name: 'Step-by-step guide' }).closest('dl'));
        Element.prototype.scrollIntoView = original;
    });
});

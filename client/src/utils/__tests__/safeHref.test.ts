import { afterEach, describe, expect, it, vi } from 'vitest';

import { isFileUrl, isLocalFileLink, openExternalLink, safeHref } from '../safeHref';

describe('safeHref', () => {
    it('passes http and https links through, trimmed', () => {
        expect(safeHref('https://example.com/a?b=c#d')).toBe('https://example.com/a?b=c#d');
        expect(safeHref('http://example.com')).toBe('http://example.com');
        expect(safeHref('  HTTPS://Example.com/x  ')).toBe('HTTPS://Example.com/x');
    });

    it('refuses every script-bearing or non-web scheme', () => {
        for (const bad of [
            'javascript:alert(1)',
            'JavaScript:alert(1)',
            ' javascript:alert(1)',
            'data:text/html,<script>alert(1)</script>',
            'vbscript:msgbox(1)',
            'blob:https://example.com/uuid',
            'mailto:someone@example.com',
            'ftp://example.com/file',
            'chrome://settings',
            'about:blank',
        ]) {
            expect(safeHref(bad), bad).toBeNull();
        }
    });

    it('refuses relative paths, empty and non-string values', () => {
        expect(safeHref('/dataset/1')).toBeNull();
        expect(safeHref('example.com')).toBeNull();
        expect(safeHref('//example.com')).toBeNull();
        expect(safeHref('')).toBeNull();
        expect(safeHref('   ')).toBeNull();
        expect(safeHref(undefined)).toBeNull();
        expect(safeHref(null)).toBeNull();
        expect(safeHref(42)).toBeNull();
        expect(safeHref({ href: 'https://example.com' })).toBeNull();
    });

    it('allows file: links only on the desktop surface', () => {
        const file = 'file:///Users/me/Documents/notes.md';
        expect(safeHref(file, 'web')).toBeNull();
        expect(safeHref(file, 'electron')).toBe(file);
        // The default surface of a test build is web.
        expect(safeHref(file)).toBeNull();
        // The desktop allowance is for file: alone, never for scripts.
        expect(safeHref('javascript:alert(1)', 'electron')).toBeNull();
    });
});

describe('isFileUrl', () => {
    it('recognises file: URLs by parsing, not by prefix', () => {
        expect(isFileUrl('file:///a/b')).toBe(true);
        expect(isFileUrl('FILE:///a/b')).toBe(true);
        expect(isFileUrl(' file:///a/b ')).toBe(true);
        expect(isFileUrl('https://example.com/file:///x')).toBe(false);
        expect(isFileUrl('/a/b')).toBe(false);
        expect(isFileUrl(undefined)).toBe(false);
    });
});

describe('isLocalFileLink', () => {
    it('accepts file: URLs and absolute paths, nothing else', () => {
        expect(isLocalFileLink('file:///Users/me/a.pdf')).toBe(true);
        expect(isLocalFileLink('/Users/me/a.pdf')).toBe(true);
        expect(isLocalFileLink('https://example.com/a.pdf')).toBe(false);
        expect(isLocalFileLink('javascript:alert(1)')).toBe(false);
        expect(isLocalFileLink('relative/a.pdf')).toBe(false);
        expect(isLocalFileLink(null)).toBe(false);
    });
});

describe('openExternalLink', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('opens http(s) links with noopener and refuses everything else', () => {
        const open = vi.spyOn(window, 'open').mockImplementation(() => null);
        expect(openExternalLink('https://example.com/doc')).toBe(true);
        expect(open).toHaveBeenCalledWith('https://example.com/doc', '_blank', 'noopener,noreferrer');

        open.mockClear();
        expect(openExternalLink('javascript:alert(1)')).toBe(false);
        expect(openExternalLink('file:///Users/me/doc.pdf')).toBe(false);
        expect(openExternalLink(undefined)).toBe(false);
        expect(open).not.toHaveBeenCalled();
    });
});

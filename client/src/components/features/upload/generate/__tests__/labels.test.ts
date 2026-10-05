import { describe, expect, it } from 'vitest';

import {
    activityLabel,
    activityUrl,
    connectionLostError,
    errorTitle,
    isHttpUrl,
    shortUrl,
    sourcesFromActivity,
    truncationNotice,
} from '../labels';

describe('generate labels', () => {
    it('names the page being read instead of a generic badge', () => {
        expect(activityLabel('fetch_url', 'https://developer.uspto.gov/api-catalog/')).toBe(
            'Reading developer.uspto.gov/api-catalog',
        );
        expect(activityLabel('fetch_url', '')).toBe('Reading a page');
        expect(activityLabel('web_search', 'USPTO 2026')).toBe('Searching the web for “USPTO 2026”');
        expect(activityLabel('query_open_dataset', 'patents')).toBe(
            'Sampling open data for “patents”',
        );
        expect(activityLabel('propose_plan', 'USPTO abstracts')).toBe(
            'Drafting the plan “USPTO abstracts”',
        );
        expect(activityLabel('list_collectors', '')).toBe('Checking which collectors are available');
        expect(activityLabel('some_new_tool', '')).toBe('some new tool');
    });

    it('links only real page fetches', () => {
        expect(activityUrl('fetch_url', 'https://a.example/x')).toBe('https://a.example/x');
        expect(activityUrl('fetch_url', 'not a url')).toBeNull();
        expect(activityUrl('fetch_url', 'javascript:alert(1)')).toBeNull();
        expect(activityUrl('web_search', 'https://a.example')).toBeNull();
        expect(isHttpUrl('HTTP://x.example')).toBe(true);
        expect(isHttpUrl('file:///etc/passwd')).toBe(false);
        expect(isHttpUrl(null)).toBe(false);
    });

    it('shortens long URLs from the middle and drops the scheme', () => {
        expect(shortUrl('https://a.example/path/')).toBe('a.example/path');
        const long = `https://a.example/${'x'.repeat(200)}/end`;
        const out = shortUrl(long, 40);
        expect(out.length).toBeLessThanOrEqual(40);
        expect(out.startsWith('a.example/')).toBe(true);
        expect(out.endsWith('/end')).toBe(true);
        expect(out).toContain('…');
    });

    it('titles errors by code and explains a lost connection', () => {
        expect(errorTitle({ code: 'provider_busy', message: '' })).toBe('The AI provider is busy');
        expect(errorTitle({ code: 'timeout', message: '' })).toBe('Still working in the background');
        expect(errorTitle({ code: 'whatever', message: '' })).toBe('The agent stopped');
        const lost = connectionLostError();
        expect(lost.code).toBe('connection_lost');
        expect(lost.recoverable).toBe(true);
        expect(lost.message).toMatch(/reload this conversation/);
    });

    it('rebuilds a sources list from the activity log', () => {
        const rows = [
            { id: 1, tool: 'fetch_url', label: '', preview: 'https://a.example/1', url: 'https://a.example/1', status: 'done' as const },
            { id: 2, tool: 'fetch_url', label: '', preview: 'https://a.example/1', url: 'https://a.example/1', status: 'done' as const },
            { id: 3, tool: 'fetch_url', label: '', preview: 'https://a.example/2', url: 'https://a.example/2', status: 'error' as const },
            { id: 4, tool: 'web_search', label: '', preview: 'uspto', url: null, status: 'done' as const },
            { id: 6, tool: 'fetch_url', label: '', preview: 'javascript:alert(1)', url: null, status: 'error' as const },
            { id: 5, tool: 'propose_plan', label: '', preview: 'plan', url: null, status: 'done' as const },
        ];
        expect(sourcesFromActivity(rows)).toEqual([
            { kind: 'page', url: 'https://a.example/1', title: null, ok: true, note: null },
            { kind: 'page', url: 'https://a.example/2', title: null, ok: false, note: null },
            { kind: 'search', url: null, title: 'uspto', ok: true, note: null },
        ]);
    });

    it('explains cut-short replies', () => {
        expect(truncationNotice('answered')).toBeNull();
        expect(truncationNotice(undefined)).toBeNull();
        expect(truncationNotice('max_iterations')).toMatch(/tool-call limit/);
        expect(truncationNotice('budget_exceeded')).toMatch(/token budget/);
        expect(truncationNotice('deadline')).toMatch(/time limit/);
        expect(truncationNotice('max_tokens')).toMatch(/length limit/);
    });
});

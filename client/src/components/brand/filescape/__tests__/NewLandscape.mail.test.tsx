import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const push = vi.fn();
vi.mock('next/navigation', () => ({
    useRouter: () => ({ push }),
}));

import NewLandscape from '../NewLandscape';

type Access = { status: 'granted' | 'denied' | 'missing' | 'unsupported'; path: string };

/** fetch stub: the two GETs the sheet makes on mount, and the POST. */
function stubFetch(provider: string, post: (body: Record<string, unknown>) => Response) {
    const posted: Record<string, unknown>[] = [];
    vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string, init?: RequestInit) => {
            if (init?.method === 'POST') {
                const body = JSON.parse(String(init.body));
                posted.push(body);
                return post(body);
            }
            if (String(url).includes('/v1/auth/me/settings')) {
                return new Response(
                    JSON.stringify({ effective_settings: { embedding_provider: provider, embedding_model: 'm' } }),
                    { status: 200 },
                );
            }
            return new Response('[]', { status: 200 });
        }),
    );
    return posted;
}

function stubElectron(access: Access | null) {
    const openSettings = vi.fn(async () => ({ success: true }));
    const api: Record<string, unknown> = { openFile: vi.fn(), chooseFolder: vi.fn() };
    if (access) {
        api.mailAccess = vi.fn(async () => access);
        api.openFullDiskAccessSettings = openSettings;
    }
    (window as unknown as { electronAPI: unknown }).electronAPI = api;
    return openSettings;
}

describe('filescape New Landscape: Map your Mail (ADR-082)', () => {
    beforeEach(() => {
        push.mockReset();
    });
    afterEach(() => {
        cleanup();
        vi.unstubAllGlobals();
        delete (window as unknown as { electronAPI?: unknown }).electronAPI;
    });

    it('is not offered by a launcher that cannot check Mail access', () => {
        stubFetch('ollama', () => new Response('{}', { status: 200 }));
        stubElectron(null);
        render(<NewLandscape />);
        expect(screen.queryByTestId('mail-door')).toBeNull();
        expect(screen.getByText('Choose Folder…')).toBeTruthy();
    });

    it('says how to grant Full Disk Access when macOS refuses, and creates nothing', async () => {
        const posted = stubFetch('ollama', () => new Response('{}', { status: 200 }));
        const openSettings = stubElectron({ status: 'denied', path: '/Users/someone/Library/Mail' });
        render(<NewLandscape />);
        fireEvent.click(screen.getByText('Map Apple Mail…'));
        await screen.findByText(/has not let filescape read your Mail/);
        expect(screen.getByText(/Full Disk Access/)).toBeTruthy();
        expect(screen.getByText(/Quit filescape and open it again/)).toBeTruthy();
        fireEvent.click(screen.getByText('Open Privacy Settings'));
        expect(openSettings).toHaveBeenCalledTimes(1);
        expect(posted).toHaveLength(0);
    });

    it('says so when there is no Mail store', async () => {
        stubFetch('ollama', () => new Response('{}', { status: 200 }));
        stubElectron({ status: 'missing', path: '/Users/someone/Library/Mail' });
        render(<NewLandscape />);
        fireEvent.click(screen.getByText('Map Apple Mail…'));
        await screen.findByText(/No Apple Mail messages were found/);
    });

    it('asks before creating, then posts the apple_mail source and opens progress', async () => {
        const posted = stubFetch(
            'ollama',
            () => new Response(JSON.stringify({ slug: 'mail-slug' }), { status: 200 }),
        );
        stubElectron({ status: 'granted', path: '/Users/someone/Library/Mail' });
        render(<NewLandscape />);
        fireEvent.click(screen.getByText('Map Apple Mail…'));
        await screen.findByText(/stay on your Mac\./);
        expect(posted).toHaveLength(0); // nothing is created before the confirmation
        fireEvent.click(screen.getByText('Create mail landscape'));
        await waitFor(() => expect(push).toHaveBeenCalledWith('/upload-progress?slug=mail-slug'));
        expect(posted).toEqual([
            {
                name: 'Mail',
                source_type: 'apple_mail',
                source_url: '/Users/someone/Library/Mail',
                description: '',
                public: false,
                settings: { engine: 'v2' },
            },
        ]);
    });

    it('warns that message text leaves the Mac when the embedder is not local', async () => {
        stubFetch('openai', () => new Response(JSON.stringify({ slug: 's' }), { status: 200 }));
        stubElectron({ status: 'granted', path: '/Users/someone/Library/Mail' });
        render(<NewLandscape />);
        await waitFor(() => expect(screen.getByText(/embeddings are computed by openai/)).toBeTruthy());
        fireEvent.click(screen.getByText('Map Apple Mail…'));
        await screen.findByText(/will be sent to openai/);
        fireEvent.click(screen.getByText('Cancel'));
        expect(screen.queryByText('Create mail landscape')).toBeNull();
    });

    it("shows the server's refusal when the store turns out to be unreadable", async () => {
        stubFetch(
            'ollama',
            () => new Response(JSON.stringify({ detail: 'This app is not allowed to read Apple Mail.' }), { status: 403 }),
        );
        stubElectron({ status: 'granted', path: '/Users/someone/Library/Mail' });
        render(<NewLandscape />);
        fireEvent.click(screen.getByText('Map Apple Mail…'));
        fireEvent.click(await screen.findByText('Create mail landscape'));
        await screen.findByText('This app is not allowed to read Apple Mail.');
        expect(push).not.toHaveBeenCalled();
    });
});

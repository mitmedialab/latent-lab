import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import React from 'react';

import GenerateUpload from '../GenerateUpload';
import { ToastProvider } from '@/contexts/ToastContext';
import { GenerateConversationSummary } from '@/types/Generate';

const now = new Date().toISOString();
const listed: GenerateConversationSummary[] = [
    { id: 1, title: 'State Laws Map', status: 'plan_proposed', dataset_id: null, updated_at: now },
    { id: 2, title: 'USPTO abstracts', status: 'scoping', dataset_id: null, updated_at: now },
];

interface Call {
    url: string;
    method: string;
}

/** A fetch stub for the panel's first render: the resume list, and a
 *  DELETE that succeeds (or fails when `deleteStatus` says so). */
function stubFetch(deleteStatus = 200) {
    const calls: Call[] = [];
    const json = (body: unknown, status = 200) => ({
        ok: status < 400,
        status,
        json: async () => body,
    });
    vi.stubGlobal(
        'fetch',
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = String(input);
            const method = init?.method ?? 'GET';
            calls.push({ url, method });
            if (method === 'GET' && url.endsWith('/generate/conversations')) {
                return json({ conversations: listed });
            }
            if (method === 'DELETE') {
                return deleteStatus === 200
                    ? json({ ok: true, dataset_id: null })
                    : json({ detail: 'The agent is still working on this conversation.' }, deleteStatus);
            }
            return json({});
        }),
    );
    return calls;
}

const renderPanel = () =>
    render(
        <ToastProvider>
            <GenerateUpload generateAvailable />
        </ToastProvider>,
    );

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('GenerateUpload layout', () => {
    it('takes its full height up front and lets the transcript fill it', async () => {
        stubFetch();
        renderPanel();
        const panel = screen.getByTestId('generate-panel');
        // Viewport-bounded fixed height from the first render — the panel
        // never grows with the transcript, the transcript scrolls inside.
        expect(panel.className).toContain('h-[clamp(');
        expect(panel.className).toContain('min-h-0');
        const transcript = screen.getByTestId('transcript');
        expect(transcript.className).toContain('flex-1');
        expect(transcript.className).toContain('min-h-0');
        expect(transcript.className).toContain('overflow-y-auto');
        expect(transcript.className).not.toContain('max-h-[480px]');
        await waitFor(() => expect(screen.getByText('State Laws Map')).toBeDefined());
    });
});

describe('GenerateUpload resume list', () => {
    it('deletes a previous conversation after an inline confirmation', async () => {
        const calls = stubFetch();
        renderPanel();
        await waitFor(() => expect(screen.getByText('State Laws Map')).toBeDefined());
        expect(screen.getAllByTestId('conversation-row')).toHaveLength(2);

        fireEvent.click(
            screen.getByRole('button', { name: 'Delete conversation “State Laws Map”' }),
        );
        const row = screen.getAllByTestId('conversation-row')[0];
        expect(within(row).getByText('Delete this chat?')).toBeDefined();

        // Keep → back to the plain row, nothing sent.
        fireEvent.click(within(row).getByRole('button', { name: 'Keep' }));
        expect(within(row).queryByText('Delete this chat?')).toBeNull();
        expect(calls.some((c) => c.method === 'DELETE')).toBe(false);

        fireEvent.click(
            screen.getByRole('button', { name: 'Delete conversation “State Laws Map”' }),
        );
        fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));

        await waitFor(() => expect(screen.queryByText('State Laws Map')).toBeNull());
        expect(screen.getByText('USPTO abstracts')).toBeDefined();
        expect(
            calls.filter((c) => c.method === 'DELETE').map((c) => c.url.split('/').slice(-3).join('/')),
        ).toEqual(['generate/conversations/1']);
        expect(screen.getByText('Conversation deleted')).toBeDefined();
    });

    it('keeps the row and explains when the server refuses the delete', async () => {
        stubFetch(409);
        renderPanel();
        await waitFor(() => expect(screen.getByText('State Laws Map')).toBeDefined());
        fireEvent.click(
            screen.getByRole('button', { name: 'Delete conversation “State Laws Map”' }),
        );
        const row = screen.getAllByTestId('conversation-row')[0];
        fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));
        await waitFor(() =>
            expect(screen.getByText('Could not delete conversation')).toBeDefined(),
        );
        expect(screen.getByText('State Laws Map')).toBeDefined();
        expect(within(row).queryByText('Delete this chat?')).toBeNull();
    });
});

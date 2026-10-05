import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import React from 'react';

import { ActivityLog, MessageBubble, SourcesList, Transcript } from '../Transcript';
import { GenerateActivity, GenerateMessage, GenerateSource } from '@/types/Generate';

const sources: GenerateSource[] = [
    {
        kind: 'page',
        url: 'https://developer.uspto.gov/api-catalog',
        title: 'USPTO API Catalog',
        ok: true,
        note: null,
    },
    {
        kind: 'page',
        url: 'https://patentsview.org/apis',
        title: null,
        ok: false,
        note: 'Error: HTTP 403 for https://patentsview.org/apis.',
    },
    { kind: 'search', url: null, title: 'USPTO 2026 abstracts', ok: false, note: 'Error: no search API key' },
];

describe('SourcesList', () => {
    it('lists every consulted source with clickable links and failure reasons', () => {
        render(<SourcesList sources={sources} />);
        const toggle = screen.getByRole('button', { name: /Sources consulted \(3, 1 usable\)/ });
        expect(toggle.getAttribute('aria-expanded')).toBe('false');
        fireEvent.click(toggle);

        const link = screen.getByRole('link', { name: 'USPTO API Catalog' });
        expect(link.getAttribute('href')).toBe('https://developer.uspto.gov/api-catalog');
        expect(link.getAttribute('target')).toBe('_blank');
        expect(link.getAttribute('rel')).toBe('noopener noreferrer');

        // A page without a title falls back to its shortened URL.
        expect(screen.getByRole('link', { name: 'patentsview.org/apis' })).toBeDefined();
        expect(screen.getByText('Error: HTTP 403 for https://patentsview.org/apis.')).toBeDefined();
        // Searches have no link but keep their query and reason.
        expect(screen.getByText('USPTO 2026 abstracts')).toBeDefined();
        expect(screen.getByText('Error: no search API key')).toBeDefined();
    });

    it('never links a non-http source URL', () => {
        render(
            <SourcesList
                sources={[
                    { kind: 'page', url: 'javascript:alert(1)', title: null, ok: false, note: 'Error: refused' },
                    { kind: 'page', url: 'https://ok.example/', title: 'OK', ok: true, note: null },
                ]}
                defaultOpen
            />,
        );
        expect(screen.queryByRole('link', { name: 'javascript:alert(1)' })).toBeNull();
        expect(screen.getByText('javascript:alert(1)')).toBeDefined();
        expect(screen.getByRole('link', { name: 'OK' }).getAttribute('href')).toBe('https://ok.example/');
    });

    it('renders nothing for an empty list', () => {
        const { container } = render(<SourcesList sources={[]} />);
        expect(container.innerHTML).toBe('');
    });
});

describe('ActivityLog', () => {
    it('names the page being read and links it', () => {
        const items: GenerateActivity[] = [
            {
                id: 1,
                tool: 'fetch_url',
                label: 'Reading developer.uspto.gov',
                preview: 'https://developer.uspto.gov/',
                url: 'https://developer.uspto.gov/',
                status: 'done',
            },
            {
                id: 2,
                tool: 'web_search',
                label: 'Searching the web for “USPTO”',
                preview: 'USPTO',
                url: null,
                status: 'running',
            },
        ];
        render(<ActivityLog items={items} />);
        const link = screen.getByRole('link', { name: 'Reading developer.uspto.gov' });
        expect(link.getAttribute('href')).toBe('https://developer.uspto.gov/');
        expect(screen.getByText('Searching the web for “USPTO”')).toBeDefined();
    });
});

describe('MessageBubble', () => {
    it('never renders an empty assistant bubble', () => {
        render(<MessageBubble message={{ role: 'assistant', text: '   ' }} />);
        expect(screen.getByText('(The agent sent no reply for this turn.)')).toBeDefined();
    });

    it('shows the cut-short notice and the sources under a reply', () => {
        render(
            <MessageBubble
                message={{
                    role: 'assistant',
                    text: 'Here is what I found.',
                    stop: 'max_iterations',
                    sources: sources.slice(0, 1),
                }}
            />,
        );
        expect(screen.getByText('Here is what I found.')).toBeDefined();
        expect(screen.getByText(/used up its tool-call limit/)).toBeDefined();
        expect(screen.getByRole('button', { name: /Sources consulted \(1\)/ })).toBeDefined();
    });

    it('renders a failed turn as partial text plus an error card with actions', () => {
        const onRetry = vi.fn();
        const onReload = vi.fn();
        const onNewConversation = vi.fn();
        const message: GenerateMessage = {
            role: 'assistant',
            text: 'I will read the USPTO API docs.',
            error: {
                code: 'provider_rejected',
                message: 'The AI provider rejected the request (tools must be defined).',
                recoverable: true,
            },
            sources: sources.slice(0, 1),
        };
        render(
            <MessageBubble
                message={message}
                errorActions={{ onRetry, onReload, onNewConversation }}
            />,
        );
        expect(screen.getByText('I will read the USPTO API docs.')).toBeDefined();
        const card = screen.getByRole('alert');
        expect(within(card).getByText('The AI provider rejected the request')).toBeDefined();
        expect(within(card).getByText(/tools must be defined/)).toBeDefined();
        fireEvent.click(within(card).getByRole('button', { name: 'Retry' }));
        fireEvent.click(within(card).getByRole('button', { name: 'Reload conversation' }));
        fireEvent.click(within(card).getByRole('button', { name: 'New conversation' }));
        expect(onRetry).toHaveBeenCalledTimes(1);
        expect(onReload).toHaveBeenCalledTimes(1);
        expect(onNewConversation).toHaveBeenCalledTimes(1);
    });

    it('offers Reload, not Retry, when the turn is still running server-side', () => {
        for (const code of ['connection_lost', 'turn_in_flight']) {
            const { unmount } = render(
                <MessageBubble
                    message={{
                        role: 'assistant',
                        text: '',
                        error: { code, message: 'still running', recoverable: true },
                    }}
                    errorActions={{ onRetry: () => {}, onReload: () => {} }}
                />,
            );
            expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
            expect(screen.getByRole('button', { name: 'Reload conversation' })).toBeDefined();
            unmount();
        }
    });

    it('offers no Retry for unrecoverable errors or a background timeout', () => {
        const { rerender } = render(
            <MessageBubble
                message={{
                    role: 'assistant',
                    text: '',
                    error: { code: 'provider_auth', message: 'bad key', recoverable: false },
                }}
                errorActions={{ onRetry: () => {}, onNewConversation: () => {} }}
            />,
        );
        expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
        expect(screen.getByRole('button', { name: 'New conversation' })).toBeDefined();
        // No text and an error → the error card alone, no empty bubble.
        expect(screen.queryByText('(The agent sent no reply for this turn.)')).toBeNull();

        rerender(
            <MessageBubble
                message={{
                    role: 'assistant',
                    text: '',
                    error: { code: 'timeout', message: 'still running', recoverable: true },
                }}
                errorActions={{ onRetry: () => {}, onReload: () => {} }}
            />,
        );
        expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
        expect(screen.getByRole('button', { name: 'Reload conversation' })).toBeDefined();
    });
});

describe('Transcript', () => {
    it('shows the streaming bubble, the live activity, and only arms actions on the latest failed turn', () => {
        const onRetry = vi.fn();
        const messages: GenerateMessage[] = [
            { role: 'user', text: 'first' },
            {
                role: 'assistant',
                text: '',
                error: { code: 'agent_error', message: 'old failure', recoverable: true },
            },
            { role: 'user', text: 'second' },
            {
                role: 'assistant',
                text: '',
                error: { code: 'agent_error', message: 'new failure', recoverable: true },
            },
        ];
        render(
            <Transcript
                messages={messages}
                streamingText="thinking out loud"
                activity={[
                    {
                        id: 1,
                        tool: 'fetch_url',
                        label: 'Reading a.example',
                        preview: 'https://a.example',
                        url: 'https://a.example',
                        status: 'running',
                    },
                ]}
                retryNotice="The AI provider is busy — retrying (attempt 1)…"
                errorActions={{ onRetry }}
            />,
        );
        expect(screen.getByText('thinking out loud')).toBeDefined();
        expect(screen.getByRole('link', { name: 'Reading a.example' })).toBeDefined();
        expect(screen.getByTestId('retry-notice').textContent).toMatch(/retrying/);
        // Two error cards, but only the latest one carries a Retry.
        expect(screen.getAllByRole('alert')).toHaveLength(2);
        expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(1);
    });

    it('hides a whitespace-only streaming bubble', () => {
        render(
            <Transcript
                messages={[{ role: 'user', text: 'hi' }]}
                streamingText={'\n\n'}
                activity={[]}
                retryNotice={null}
            />,
        );
        // Only the user bubble is in the transcript.
        expect(screen.getByTestId('transcript').querySelectorAll('.bg-gray-800')).toHaveLength(0);
    });
});

describe('Transcript sizing and footer', () => {
    it('grows up to a cap by default', () => {
        render(<Transcript messages={[]} streamingText="" activity={[]} retryNotice={null} />);
        const box = screen.getByTestId('transcript');
        expect(box.className).toContain('max-h-[480px]');
        expect(box.className).toContain('overflow-y-auto');
    });

    it('fills a fixed-height parent when told to, and renders children inside the scroll box', () => {
        render(
            <Transcript
                messages={[{ role: 'user', text: 'hi' }]}
                streamingText=""
                activity={[]}
                retryNotice={null}
                className="flex-1 min-h-0"
            >
                <div data-testid="approval-card">plan</div>
            </Transcript>,
        );
        const box = screen.getByTestId('transcript');
        expect(box.className).toContain('flex-1');
        expect(box.className).not.toContain('max-h-[480px]');
        // The card sits after the newest turn, inside the same scroll box —
        // so it can never push the composer below the fold.
        const card = within(box).getByTestId('approval-card');
        expect(box.lastElementChild).toBe(card);
    });
});

describe('MessageBubble markdown', () => {
    it('renders the agent reply as markdown instead of showing the syntax', () => {
        const text = [
            'Here is the **plan** for `web_fetch`:',
            '',
            '| field | meaning |',
            '| --- | --- |',
            '| `title` | Bill title |',
            '',
            '- one',
            '- two',
            '',
            '---',
            '',
            'See [OpenStates](https://openstates.org/) and <script>alert(1)</script> more.',
        ].join('\n');
        render(<MessageBubble message={{ role: 'assistant', text }} />);
        const box = screen.getByTestId('markdown');
        // Emphasis, code, table and list become elements — no literal markers.
        expect(within(box).getByText('plan').tagName).toBe('STRONG');
        expect(within(box).getAllByText('web_fetch')[0].tagName).toBe('CODE');
        expect(within(box).getByRole('table')).toBeDefined();
        expect(within(box).getByRole('columnheader', { name: 'field' })).toBeDefined();
        expect(within(box).getByRole('cell', { name: 'Bill title' })).toBeDefined();
        expect(within(box).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['one', 'two']);
        expect(within(box).getByRole('separator')).toBeDefined();
        expect(box.textContent).not.toContain('**');
        expect(box.textContent).not.toContain('| ---');
        // Links open in a new tab; raw HTML tags are dropped, never rendered
        // (the text between them stays as text).
        const link = within(box).getByRole('link', { name: 'OpenStates' });
        expect(link.getAttribute('target')).toBe('_blank');
        expect(link.getAttribute('rel')).toBe('noopener noreferrer');
        expect(box.querySelector('script')).toBeNull();
        expect(box.innerHTML).not.toContain('<script');
        expect(box.textContent).not.toContain('<script>');
    });

    it('keeps single line breaks and keeps user messages as plain text', () => {
        render(<MessageBubble message={{ role: 'assistant', text: 'line one\nline two' }} />);
        expect(screen.getByTestId('markdown').querySelector('br')).not.toBeNull();

        render(<MessageBubble message={{ role: 'user', text: '**not bold**' }} />);
        expect(screen.getByText('**not bold**')).toBeDefined();
    });

    it('never turns a non-web link into a navigable anchor', () => {
        render(
            <MessageBubble
                message={{ role: 'assistant', text: '[x](javascript:alert(1)) [y](/relative) [z](https://ok.example/)' }}
            />,
        );
        const box = screen.getByTestId('markdown');
        expect(within(box).getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
            'https://ok.example/',
        ]);
        expect(within(box).getByText('x').tagName).toBe('SPAN');
    });
});

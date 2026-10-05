import { describe, expect, it, vi } from 'vitest';

import { readSseStream } from '@/lib/sse';

/** Build a Response whose body streams the given chunks in order. */
const streamResponse = (chunks: string[]): Response => {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
        start(controller) {
            for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
            controller.close();
        },
    });
    return new Response(body);
};

const frame = (event: string, data: unknown) =>
    `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

const collect = () => {
    const calls: unknown[][] = [];
    const cb = {
        onToolEvent: vi.fn((...a: unknown[]) => calls.push(['tool', ...a])),
        onToolEnd: vi.fn((...a: unknown[]) => calls.push(['tool_end', ...a])),
        onRetry: vi.fn((...a: unknown[]) => calls.push(['retry', ...a])),
        onTextDelta: vi.fn((...a: unknown[]) => calls.push(['text', ...a])),
        onDone: vi.fn((...a: unknown[]) => calls.push(['done', ...a])),
        onError: vi.fn((...a: unknown[]) => calls.push(['error', ...a])),
    };
    return { calls, cb };
};

describe('readSseStream', () => {
    it('delivers tool_start with the page URL, tool_end with the outcome, text, and done', async () => {
        const { calls, cb } = collect();
        const outcome = await readSseStream(
            streamResponse([
                frame('tool_start', { name: 'fetch_url', preview: 'https://developer.uspto.gov/' }),
                frame('tool_end', {
                    name: 'fetch_url',
                    preview: 'https://developer.uspto.gov/',
                    result_preview: '# USPTO',
                    ok: true,
                }),
                frame('text_delta', { chunk: 'Hello' }),
                frame('done', { answer: 'Hello', sources: [] }),
            ]),
            cb,
        );
        expect(outcome).toBe('done');
        expect(calls).toEqual([
            ['tool', 'fetch_url', 'https://developer.uspto.gov/'],
            [
                'tool_end',
                {
                    name: 'fetch_url',
                    preview: 'https://developer.uspto.gov/',
                    result_preview: '# USPTO',
                    ok: true,
                },
            ],
            ['tool', '', ''],
            ['text', 'Hello'],
            ['done', { answer: 'Hello', sources: [] }],
        ]);
    });

    it('ignores keepalive comment lines and unknown events, even split across chunks', async () => {
        const { calls, cb } = collect();
        const text = `: keepalive\n\n${frame('mystery', { x: 1 })}: keepalive\n\n${frame(
            'text_delta',
            { chunk: 'a' },
        )}${frame('done', { answer: 'a' })}`;
        // Split at awkward byte boundaries.
        const chunks = [text.slice(0, 7), text.slice(7, 40), text.slice(40)];
        const outcome = await readSseStream(streamResponse(chunks), cb);
        expect(outcome).toBe('done');
        expect(calls).toEqual([['text', 'a'], ['done', { answer: 'a' }]]);
    });

    it('forwards the full error payload and reports the error outcome', async () => {
        const { calls, cb } = collect();
        const payload = {
            message: 'busy',
            status: 503,
            code: 'provider_busy',
            recoverable: true,
            partial_answer: 'so far',
            sources: [{ kind: 'page', url: 'https://a.example', title: null, ok: true, note: null }],
        };
        const outcome = await readSseStream(
            streamResponse([frame('error', payload), frame('done', { answer: 'never' })]),
            cb,
        );
        expect(outcome).toBe('error');
        expect(calls).toEqual([['error', 'busy', 503, payload]]);
    });

    it('reports "ended" when the body closes without a terminal event', async () => {
        const { calls, cb } = collect();
        const outcome = await readSseStream(
            streamResponse([
                frame('tool_start', { name: 'fetch_url', preview: 'https://a.example' }),
                frame('text_delta', { chunk: 'partial' }),
            ]),
            cb,
        );
        expect(outcome).toBe('ended');
        expect(calls).toEqual([['tool', 'fetch_url', 'https://a.example'], ['text', 'partial']]);
    });

    it('logs a malformed frame and keeps reading', async () => {
        const { calls, cb } = collect();
        const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
        try {
            const outcome = await readSseStream(
                streamResponse([
                    'event: done\ndata: {not json\n\n',
                    frame('done', { answer: 'ok' }),
                ]),
                cb,
            );
            expect(outcome).toBe('done');
            expect(calls).toEqual([['done', { answer: 'ok' }]]);
            expect(spy).toHaveBeenCalledWith('[sse] malformed frame', 'done', '{not json');
        } finally {
            spy.mockRestore();
        }
    });

    it('surfaces retry events', async () => {
        const { calls, cb } = collect();
        await readSseStream(
            streamResponse([
                frame('retry', { attempt: 1, delay_seconds: 2, reason: 'overloaded' }),
                frame('done', { answer: 'ok' }),
            ]),
            cb,
        );
        expect(calls[0]).toEqual(['retry', { attempt: 1, delay_seconds: 2, reason: 'overloaded' }]);
    });

    it('tolerates callers that omit the optional hooks', async () => {
        const onDone = vi.fn();
        const outcome = await readSseStream(
            streamResponse([
                frame('tool_end', { name: 'x', ok: false }),
                frame('retry', { attempt: 1 }),
                frame('done', { ok: true }),
            ]),
            {
                onToolEvent: () => {},
                onTextDelta: () => {},
                onDone,
                onError: () => {},
            },
        );
        expect(outcome).toBe('done');
        expect(onDone).toHaveBeenCalledWith({ ok: true });
    });
});

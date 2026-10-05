// Shared SSE reader for the streaming agent endpoints (QA's
// /qa-agent-stream and the Generate conversation stream). Both speak the
// same line protocol: `event: <name>` lines followed by `data: <json>`
// lines, with the tool_start / tool_end / text_delta / retry / done /
// error vocabulary, plus `: keepalive` comment lines the server sends
// while the agent is silent (ignored here, as the SSE spec requires).
//
// The reader resolves with how the stream ended: 'done' or 'error' after
// the matching terminal event, or 'ended' when the response body closed
// without either — a proxy timeout or dropped connection — so callers
// can tell "the agent finished" from "we lost the agent".

export interface SseToolEndPayload {
    name: string;
    preview: string;
    result_preview: string;
    ok: boolean;
}

export interface SseRetryPayload {
    attempt: number;
    delay_seconds: number;
    reason: string;
}

export interface SseErrorPayload {
    message: string;
    status?: number;
    code?: string;
    recoverable?: boolean;
    [key: string]: unknown;
}

export type SseOutcome = 'done' | 'error' | 'ended';

export interface SseStreamCallbacks<TDone = unknown> {
    // tool_start → (name, preview); tool_end → ('', '') to clear.
    onToolEvent: (name: string, preview: string) => void;
    onTextDelta: (chunk: string) => void;
    onDone: (result: TDone) => void;
    onError: (message: string, status?: number, payload?: SseErrorPayload) => void;
    // Optional richer hooks; callers that only need the basics omit them.
    onToolEnd?: (payload: SseToolEndPayload) => void;
    onRetry?: (payload: SseRetryPayload) => void;
}

export async function readSseStream<TDone = unknown>(
    response: Response,
    callbacks: SseStreamCallbacks<TDone>,
): Promise<SseOutcome> {
    const reader = response.body!.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let eventName = '';

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop()!;

            for (const line of lines) {
                if (line.startsWith(':')) {
                    // Comment / keepalive line — nothing to deliver.
                    continue;
                }
                if (line.startsWith('event: ')) {
                    eventName = line.slice(7).trim();
                } else if (line.startsWith('data: ')) {
                    let data: any;
                    try {
                        data = JSON.parse(line.slice(6));
                    } catch {
                        // A malformed terminal frame would otherwise read as
                        // a dropped connection — leave a trace for support.
                        console.error(
                            '[sse] malformed frame',
                            eventName,
                            line.slice(6, 86),
                        );
                        eventName = '';
                        continue;
                    }
                    if (eventName === 'tool_start') {
                        callbacks.onToolEvent(data.name as string, (data.preview as string) ?? '');
                    } else if (eventName === 'tool_end') {
                        callbacks.onToolEnd?.({
                            name: (data.name as string) ?? '',
                            preview: (data.preview as string) ?? '',
                            result_preview: (data.result_preview as string) ?? '',
                            ok: data.ok !== false,
                        });
                        callbacks.onToolEvent('', '');
                    } else if (eventName === 'text_delta') {
                        callbacks.onTextDelta(data.chunk as string);
                    } else if (eventName === 'retry') {
                        callbacks.onRetry?.(data as SseRetryPayload);
                    } else if (eventName === 'done') {
                        callbacks.onDone(data as TDone);
                        return 'done';
                    } else if (eventName === 'error') {
                        callbacks.onError(
                            data.message as string,
                            data.status as number | undefined,
                            data as SseErrorPayload,
                        );
                        return 'error';
                    }
                    eventName = '';
                }
            }
        }
    } finally {
        reader.releaseLock();
    }
    return 'ended';
}

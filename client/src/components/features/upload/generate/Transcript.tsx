'use client';

// Presentational pieces of the Generate chat transcript. Pure props in,
// markup out — no fetches, no stores — so GenerateUpload keeps the state
// machine and these stay unit-testable.

import { ReactNode, useEffect, useRef, useState } from 'react';
import classNames from 'classnames';

import { Button } from '@/components/ui/button';
import { Icon } from '@/components/ui/icons';
import { Markdown } from '@/components/ui/markdown';
import {
    GenerateActivity,
    GenerateMessage,
    GenerateSource,
    GenerateTurnError,
} from '@/types/Generate';
import { errorTitle, isHttpUrl, shortUrl, truncationNotice } from './labels';

const KIND_LABELS: Record<GenerateSource['kind'], string> = {
    page: 'page',
    search: 'web search',
    open_data: 'open data',
};

const externalLinkProps = {
    target: '_blank',
    rel: 'noopener noreferrer',
} as const;

/** The consulted-source list under an assistant turn: every page the
 *  agent read (clickable), every search it ran, every open-data sample,
 *  with the reason when a source was not usable. */
export function SourcesList({
    sources,
    defaultOpen = false,
}: {
    sources: GenerateSource[];
    defaultOpen?: boolean;
}) {
    const [open, setOpen] = useState(defaultOpen);
    if (!sources || sources.length === 0) return null;
    const usable = sources.filter((s) => s.ok).length;
    return (
        <div className="flex flex-col gap-1 mt-2" data-testid="sources-list">
            <button
                type="button"
                onClick={() => setOpen((v) => !v)}
                aria-expanded={open}
                className="flex items-center gap-1 bg-transparent border-none p-0 text-custom-gray-200 text-xs cursor-pointer hover:text-white text-left"
            >
                <Icon
                    name="chevronDown"
                    size={12}
                    className={classNames('transition-transform', {
                        '-rotate-90': !open,
                    })}
                />
                Sources consulted ({sources.length}
                {usable !== sources.length ? `, ${usable} usable` : ''})
            </button>
            {open && (
                <ul className="list-none m-0 p-0 flex flex-col gap-1">
                    {sources.map((source, i) => (
                        <li
                            key={`${i}:${source.kind}:${source.url ?? source.title ?? ''}`}
                            className="flex items-start gap-2 text-xs"
                        >
                            <span
                                className={classNames(
                                    'shrink-0 mt-[1px]',
                                    source.ok ? 'text-green-400' : 'text-red-400',
                                )}
                                aria-label={source.ok ? 'usable' : 'not usable'}
                            >
                                {source.ok ? '✓' : '✕'}
                            </span>
                            <span className="flex flex-col min-w-0">
                                <span className="flex items-baseline gap-2 min-w-0">
                                    <span className="text-custom-gray-400 uppercase tracking-wide text-[10px] shrink-0">
                                        {KIND_LABELS[source.kind] ?? source.kind}
                                    </span>
                                    {isHttpUrl(source.url) ? (
                                        <a
                                            href={source.url}
                                            {...externalLinkProps}
                                            className="text-custom-blue-400 underline truncate"
                                            title={source.url}
                                        >
                                            {source.title || shortUrl(source.url)}
                                        </a>
                                    ) : (
                                        <span className="text-white truncate">
                                            {source.title || source.url || '—'}
                                        </span>
                                    )}
                                </span>
                                {isHttpUrl(source.url) && source.title && (
                                    <span className="text-custom-gray-400 truncate">
                                        {shortUrl(source.url)}
                                    </span>
                                )}
                                {!source.ok && source.note && (
                                    <span className="text-red-400">{source.note}</span>
                                )}
                            </span>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

/** The live activity log while a turn streams: one row per tool call,
 *  naming the page or query, with a spinner / check / cross. */
export function ActivityLog({ items }: { items: GenerateActivity[] }) {
    if (items.length === 0) return null;
    return (
        <ul
            className="list-none m-0 p-0 flex flex-col gap-1 self-start max-w-[85%]"
            data-testid="activity-log"
            aria-live="polite"
        >
            {items.map((item) => (
                <li
                    key={item.id}
                    className="flex items-center gap-2 text-xs text-custom-gray-200"
                >
                    {item.status === 'running' ? (
                        <Icon name="loading" size={12} className="animate-spin shrink-0" />
                    ) : (
                        <span
                            className={classNames(
                                'shrink-0',
                                item.status === 'done' ? 'text-green-400' : 'text-red-400',
                            )}
                        >
                            {item.status === 'done' ? '✓' : '✕'}
                        </span>
                    )}
                    {isHttpUrl(item.url) ? (
                        <a
                            href={item.url}
                            {...externalLinkProps}
                            className="text-custom-blue-400 underline truncate"
                            title={item.url}
                        >
                            {item.label}
                        </a>
                    ) : (
                        <span className={classNames('truncate', { italic: item.status === 'running' })}>
                            {item.label}
                        </span>
                    )}
                </li>
            ))}
        </ul>
    );
}

export interface TurnErrorActions {
    onRetry?: () => void;
    onReload?: () => void;
    onNewConversation?: () => void;
    busy?: boolean;
}

/** Inline error card in the transcript: what happened, and what to do. */
export function TurnErrorCard({
    error,
    actions,
}: {
    error: GenerateTurnError;
    actions?: TurnErrorActions;
}) {
    const recoverable = error.recoverable !== false;
    return (
        <div
            className="bg-red-900/20 border border-red-500 border-solid rounded-lg p-3 flex flex-col gap-2 self-start max-w-[85%]"
            role="alert"
            data-testid="turn-error"
        >
            <span className="text-red-400 text-sm font-medium">{errorTitle(error)}</span>
            <span className="text-white text-sm whitespace-pre-wrap break-words">
                {error.message}
            </span>
            {actions && (
                <div className="flex flex-wrap gap-2">
                    {recoverable &&
                        actions.onRetry &&
                        // A turn that is still running server-side must not be
                        // resent — Reload is the right action for these.
                        !['timeout', 'connection_lost', 'turn_in_flight'].includes(
                            error.code,
                        ) && (
                        <Button
                            size="small"
                            onClick={actions.onRetry}
                            disabled={actions.busy}
                            className="px-3"
                        >
                            Retry
                        </Button>
                    )}
                    {actions.onReload && (
                        <Button
                            size="small"
                            variant="outline"
                            onClick={actions.onReload}
                            disabled={actions.busy}
                            className="px-3"
                        >
                            Reload conversation
                        </Button>
                    )}
                    {actions.onNewConversation && (
                        <Button
                            size="small"
                            variant="outline"
                            onClick={actions.onNewConversation}
                            disabled={actions.busy}
                            className="px-3"
                        >
                            New conversation
                        </Button>
                    )}
                </div>
            )}
        </div>
    );
}

/** One transcript entry. An assistant turn shows its text (never an
 *  empty bubble), a cut-short notice, its sources, and its error card. */
export function MessageBubble({
    message,
    errorActions,
}: {
    message: GenerateMessage;
    errorActions?: TurnErrorActions;
}) {
    if (message.role === 'user') {
        return (
            <div className="rounded-lg px-4 py-2 max-w-[85%] text-sm whitespace-pre-wrap break-words bg-custom-blue-500 text-white self-end">
                {message.text}
            </div>
        );
    }
    const text = message.text?.trim() ?? '';
    const notice = truncationNotice(message.stop);
    return (
        <div className="flex flex-col gap-1 self-start max-w-[85%] w-full">
            {(text || !message.error) && (
                <div
                    className={classNames(
                        'rounded-lg px-4 py-2 text-sm break-words bg-gray-800',
                        text ? 'text-white' : 'text-custom-gray-200 italic',
                    )}
                >
                    {/* Agent replies are markdown (tables, lists, emphasis) —
                        render them, never show the syntax. */}
                    {text ? <Markdown text={text} /> : '(The agent sent no reply for this turn.)'}
                </div>
            )}
            {notice && <span className="text-yellow-400 text-xs">{notice}</span>}
            {message.sources && message.sources.length > 0 && (
                <SourcesList sources={message.sources} />
            )}
            {message.error && <TurnErrorCard error={message.error} actions={errorActions} />}
        </div>
    );
}

export interface TranscriptProps {
    messages: GenerateMessage[];
    streamingText: string;
    activity: GenerateActivity[];
    retryNotice: string | null;
    errorActions?: TurnErrorActions;
    /** Sizing override for the scroll box. The default grows with the
     *  transcript up to a cap; a parent that fixes the panel height passes
     *  `flex-1 min-h-0` so the box fills it and scrolls inside. */
    className?: string;
    /** Rendered after the newest turn, inside the scroll box — the
     *  credential forms and the approval card live here so they never push
     *  the composer off-screen. */
    children?: ReactNode;
}

export function Transcript({
    messages,
    streamingText,
    activity,
    retryNotice,
    errorActions,
    className,
    children,
}: TranscriptProps) {
    const lastAssistantIndex = (() => {
        for (let i = messages.length - 1; i >= 0; i -= 1) {
            if (messages[i].role === 'assistant') return i;
        }
        return -1;
    })();
    // Keep the newest content in view (the live activity log and streaming
    // bubble append at the bottom of a box that scrolls) — unless the user
    // has scrolled up to read something, in which case leave them alone.
    const boxRef = useRef<HTMLDivElement | null>(null);
    const stickToBottomRef = useRef(true);
    useEffect(() => {
        const el = boxRef.current;
        if (!el || !stickToBottomRef.current) return;
        el.scrollTop = el.scrollHeight;
    }, [messages, streamingText, activity, retryNotice, children]);
    return (
        <div
            ref={boxRef}
            onScroll={(e) => {
                const el = e.currentTarget;
                stickToBottomRef.current =
                    el.scrollHeight - el.scrollTop - el.clientHeight < 40;
            }}
            className={classNames(
                'flex flex-col gap-3 bg-black/40 border border-custom-gray-300 border-solid rounded-lg p-4 overflow-y-auto',
                className ?? 'min-h-[160px] max-h-[480px]',
            )}
            data-testid="transcript"
        >
            {messages.length === 0 && !streamingText && activity.length === 0 && (
                <span className="text-custom-gray-200 text-sm">
                    Describe the dataset you want — the agent scopes real sources,
                    estimates size and cost, and proposes a plan for your approval.
                    Every page it reads is listed so you can check it. Nothing is
                    collected until you approve.
                </span>
            )}
            {messages.map((message, i) => (
                <MessageBubble
                    key={i}
                    message={message}
                    // Only the latest failed turn offers actions — retrying
                    // an older one would resend the wrong message.
                    errorActions={i === lastAssistantIndex ? errorActions : undefined}
                />
            ))}
            {streamingText.trim() && (
                <div className="rounded-lg px-4 py-2 max-w-[85%] w-full text-sm break-words bg-gray-800 text-white self-start">
                    <Markdown text={streamingText} />
                </div>
            )}
            <ActivityLog items={activity} />
            {retryNotice && (
                <span className="text-yellow-400 text-xs self-start" data-testid="retry-notice">
                    {retryNotice}
                </span>
            )}
            {children}
        </div>
    );
}

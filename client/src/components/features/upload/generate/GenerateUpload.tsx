'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import classNames from 'classnames';
import { formatDistanceToNow } from 'date-fns';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { Markdown } from '@/components/ui/markdown';
import { useToast } from '@/contexts/ToastContext';
import { BASE_URL } from '@/constants';
import { readSseStream, SseErrorPayload } from '@/lib/sse';
import {
    GenerateActivity,
    GenerateConversationCreated,
    GenerateConversationDetail,
    GenerateConversationStatus,
    GenerateConversationSummary,
    GenerateDonePayload,
    GenerateErrorPayload,
    GenerateMessage,
    GeneratePendingCredential,
    GeneratePlan,
    GenerateSource,
    GenerateStatusResponse,
    GenerateTurnError,
} from '@/types/Generate';
import { UploadHeader } from '../components/UploadHeader';
import { Transcript } from './Transcript';
import {
    activityLabel,
    activityUrl,
    connectionLostError,
    shortUrl,
    sourcesFromActivity,
} from './labels';

interface GenerateUploadProps {
    generateAvailable: boolean;
}

// Conversation statuses where the panel shows build progress instead of
// the chat composer (spec §3 lifecycle).
const BUILD_STATUSES: GenerateConversationStatus[] = [
    'approved',
    'building',
    'built',
    'build_failed',
];

const POLL_BASE_MS = 10_000;
const POLL_MAX_MS = 60_000;

// Rows shown in the resume list (the list box scrolls past ~4).
const MAX_LISTED_CONVERSATIONS = 8;

// While chatting, the panel takes its full height up front — bounded by
// the viewport (the page chrome above the card is ~400px) — and the
// transcript scrolls inside it with the composer pinned below, instead of
// growing with every turn until the whole window has to scroll.
const CHAT_PANEL_HEIGHT_CLASS = 'h-[clamp(480px,calc(100vh_-_400px),760px)] min-h-0';

const relativeTime = (iso: string): string => {
    try {
        return formatDistanceToNow(new Date(iso), { addSuffix: true });
    } catch {
        return '';
    }
};

const formatInterval = (seconds?: number): string => {
    if (!seconds || seconds <= 0) return '';
    if (seconds % 86400 === 0) return `${seconds / 86400}d`;
    if (seconds % 3600 === 0) return `${seconds / 3600}h`;
    if (seconds % 60 === 0) return `${seconds / 60}m`;
    return `${seconds}s`;
};

const externalLinkProps = { target: '_blank', rel: 'noopener noreferrer' } as const;

export default function GenerateUpload({ generateAvailable }: GenerateUploadProps) {
    const { showToast } = useToast();

    // Resume list + active conversation.
    const [conversations, setConversations] = useState<GenerateConversationSummary[]>([]);
    const [conversationId, setConversationId] = useState<number | null>(null);
    const [conversationStatus, setConversationStatus] =
        useState<GenerateConversationStatus | null>(null);

    // Chat transcript + composer.
    const [messages, setMessages] = useState<GenerateMessage[]>([]);
    const [input, setInput] = useState('');
    const [isStreaming, setIsStreaming] = useState(false);
    const [streamingText, setStreamingText] = useState('');
    // The live activity log for the turn in flight: every tool call with
    // the page URL / query, so "reading a page" always says which page.
    const [activity, setActivity] = useState<GenerateActivity[]>([]);
    const [retryNotice, setRetryNotice] = useState<string | null>(null);
    // 501 from the message endpoint or the SSE error event: the chat
    // provider on this deployment cannot drive tools. Deployment-level, so
    // it persists across conversations.
    const [notSupported, setNotSupported] = useState(false);

    // Credential capture. Drafts are keyed by provider and dropped the
    // moment the secret is posted — never echoed into the transcript.
    const [pendingCredentials, setPendingCredentials] = useState<GeneratePendingCredential[]>([]);
    const [credentialDrafts, setCredentialDrafts] = useState<Record<string, string>>({});
    const [credentialSubmitting, setCredentialSubmitting] = useState<string | null>(null);
    const [storedCredentials, setStoredCredentials] = useState<string[]>([]);

    // Approval card.
    const [proposedPlan, setProposedPlan] = useState<GeneratePlan | null>(null);
    const [planDismissed, setPlanDismissed] = useState(false);
    const [sourcesConfirmed, setSourcesConfirmed] = useState(false);
    const [approving, setApproving] = useState(false);

    // Build mode.
    const [buildStatus, setBuildStatus] = useState<GenerateStatusResponse | null>(null);
    const [cancelRequested, setCancelRequested] = useState(false);
    const [recollecting, setRecollecting] = useState(false);

    // Resume-list deletion: the row asks for confirmation inline, then the
    // DELETE is in flight until the list drops the row.
    const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
    const [deletingId, setDeletingId] = useState<number | null>(null);

    // Mirrors streamingText so the SSE error handler can salvage a
    // partially streamed answer without a side effect inside a state
    // updater (which StrictMode may run twice).
    const streamedRef = useRef('');
    // Turn generation: handleSend captures the value at send time and
    // every SSE callback (and the catch/finally) no-ops when it no longer
    // matches — so a turn left in flight while the user switches
    // conversations can never bleed its done/text events (or a stale
    // approval card) into the newly loaded conversation's state.
    const turnGenerationRef = useRef(0);
    // Mirrors storedCredentials so the onDone merge (which runs inside a
    // closure captured at send time) always sees the current stored set.
    const storedCredentialsRef = useRef<string[]>([]);
    // The last message the user sent — what "Retry" resends.
    const lastUserTextRef = useRef('');
    // Monotonic ids for activity rows, and a mirror of the activity list so
    // SSE callbacks (closures captured at send time) can read the current
    // rows without a side effect inside a state updater.
    const activityIdRef = useRef(0);
    const activityRef = useRef<GenerateActivity[]>([]);
    // The in-flight turn's fetch, aborted on unmount (tab switch, Home).
    const abortRef = useRef<AbortController | null>(null);
    // Re-fetch bookkeeping for a conversation whose turn is still running
    // server-side (GET .../{id} says in_flight).
    const detailPollGenerationRef = useRef(0);
    const detailPollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    // A turn still running server-side for the loaded conversation: the
    // transcript shows a pending row and the composer waits for it.
    const [awaitingReply, setAwaitingReply] = useState(false);
    // Load supersession: a conversation click that resolves after a newer
    // click must not write its state over the newer conversation.
    const loadGenerationRef = useRef(0);
    const [loadingConversation, setLoadingConversation] = useState(false);
    // Poll bookkeeping: bumping the generation invalidates any in-flight
    // tick, so switching conversations can never interleave loops.
    const pollGenerationRef = useRef(0);
    const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const pollDelayRef = useRef(POLL_BASE_MS);
    const lastStatusJsonRef = useRef('');
    const terminalToastShownRef = useRef(false);

    const refreshConversations = useCallback(async () => {
        try {
            const r = await fetch(`${BASE_URL}/generate/conversations`, {
                credentials: 'include',
            });
            if (!r.ok) return;
            const data = await r.json();
            if (Array.isArray(data?.conversations)) {
                setConversations(data.conversations);
            }
        } catch {
            // Best-effort — the resume list is a convenience.
        }
    }, []);

    useEffect(() => {
        if (!generateAvailable) return;
        let cancelled = false;
        (async () => {
            try {
                const r = await fetch(`${BASE_URL}/generate/conversations`, {
                    credentials: 'include',
                });
                if (!r.ok) return;
                const data = await r.json();
                if (!cancelled && Array.isArray(data?.conversations)) {
                    setConversations(data.conversations);
                }
            } catch {
                // Best-effort — the resume list is a convenience.
            }
        })();
        return () => {
            cancelled = true;
        };
    }, [generateAvailable]);

    const stopPolling = useCallback(() => {
        pollGenerationRef.current += 1;
        if (pollTimerRef.current) {
            clearTimeout(pollTimerRef.current);
            pollTimerRef.current = null;
        }
    }, []);

    const stopDetailPolling = useCallback(() => {
        detailPollGenerationRef.current += 1;
        if (detailPollTimerRef.current) {
            clearTimeout(detailPollTimerRef.current);
            detailPollTimerRef.current = null;
        }
    }, []);

    const updateActivity = (next: GenerateActivity[]) => {
        activityRef.current = next;
        setActivity(next);
    };

    // Abort the in-flight stream when the panel unmounts; the turn keeps
    // running (and persisting) on the server.
    useEffect(
        () => () => {
            turnGenerationRef.current += 1;
            abortRef.current?.abort();
            stopDetailPolling();
        },
        [stopDetailPolling],
    );

    // Poll GET .../status: immediately, then every 10s with ×1.5 backoff
    // capped at 60s, resetting to 10s whenever the payload changes.
    // `suppressInitialTerminalToast` (set when a conversation is being
    // reopened) marks the terminal toast as already shown if the FIRST
    // response is already terminal — the toast only fires on a
    // transition observed live, not on every reopen.
    const startPolling = useCallback(
        (id: number, opts?: { suppressInitialTerminalToast?: boolean }) => {
            stopPolling();
            const generation = pollGenerationRef.current;
            pollDelayRef.current = POLL_BASE_MS;
            lastStatusJsonRef.current = '';
            let firstResponse = true;

            const tick = async () => {
                if (generation !== pollGenerationRef.current) return;
                let terminal = false;
                try {
                    const r = await fetch(
                        `${BASE_URL}/generate/conversations/${id}/status`,
                        { credentials: 'include' },
                    );
                    if (r.ok) {
                        const data = (await r.json()) as GenerateStatusResponse;
                        if (generation !== pollGenerationRef.current) return;
                        if (firstResponse) {
                            firstResponse = false;
                            if (
                                opts?.suppressInitialTerminalToast &&
                                (data.conversation_status === 'built' ||
                                    data.conversation_status === 'build_failed' ||
                                    data.conversation_status === 'dataset_deleted')
                            ) {
                                terminalToastShownRef.current = true;
                            }
                        }
                        const asJson = JSON.stringify(data);
                        if (asJson !== lastStatusJsonRef.current) {
                            lastStatusJsonRef.current = asJson;
                            pollDelayRef.current = POLL_BASE_MS;
                            setBuildStatus(data);
                            setConversationStatus(data.conversation_status);
                        } else {
                            pollDelayRef.current = Math.min(
                                pollDelayRef.current * 1.5,
                                POLL_MAX_MS,
                            );
                        }
                        if (data.conversation_status === 'dataset_deleted') {
                            // Terminal: the dataset behind this conversation
                            // is gone — stop polling; the panel explains.
                            terminal = true;
                            if (!terminalToastShownRef.current) {
                                terminalToastShownRef.current = true;
                                showToast({
                                    title: 'Dataset deleted',
                                    description:
                                        'The dataset behind this conversation was deleted.',
                                    variant: 'error',
                                });
                            }
                        } else if (data.dataset_status === 'complete') {
                            terminal = true;
                            if (!terminalToastShownRef.current) {
                                terminalToastShownRef.current = true;
                                showToast({
                                    title: 'Dataset built',
                                    description: 'Your map is ready to open.',
                                    variant: 'success',
                                });
                            }
                        } else if (data.dataset_status === 'error') {
                            terminal = true;
                            if (!terminalToastShownRef.current) {
                                terminalToastShownRef.current = true;
                                showToast({
                                    title: 'Build failed',
                                    description:
                                        data.partial?.reason ||
                                        data.jobs?.recent_failures?.[0]?.error ||
                                        'The collection job hit an error.',
                                    variant: 'error',
                                });
                            }
                        }
                    } else {
                        pollDelayRef.current = Math.min(
                            pollDelayRef.current * 1.5,
                            POLL_MAX_MS,
                        );
                    }
                } catch {
                    // Network hiccup — keep polling with backoff.
                    pollDelayRef.current = Math.min(
                        pollDelayRef.current * 1.5,
                        POLL_MAX_MS,
                    );
                }
                if (terminal || generation !== pollGenerationRef.current) return;
                pollTimerRef.current = setTimeout(tick, pollDelayRef.current);
            };

            void tick();
        },
        [showToast, stopPolling],
    );

    useEffect(() => stopPolling, [stopPolling]);

    const resetConversation = useCallback(() => {
        stopPolling();
        stopDetailPolling();
        // Invalidate any in-flight SSE turn: its callbacks check this
        // generation and no-op once it moves on.
        turnGenerationRef.current += 1;
        loadGenerationRef.current += 1;
        setLoadingConversation(false);
        abortRef.current?.abort();
        abortRef.current = null;
        streamedRef.current = '';
        activityRef.current = [];
        setAwaitingReply(false);
        storedCredentialsRef.current = [];
        lastUserTextRef.current = '';
        terminalToastShownRef.current = false;
        setConversationId(null);
        setConversationStatus(null);
        setMessages([]);
        setInput('');
        setIsStreaming(false);
        setStreamingText('');
        setActivity([]);
        setRetryNotice(null);
        setPendingCredentials([]);
        setCredentialDrafts({});
        setCredentialSubmitting(null);
        setStoredCredentials([]);
        setProposedPlan(null);
        setPlanDismissed(false);
        setSourcesConfirmed(false);
        setApproving(false);
        setBuildStatus(null);
        setCancelRequested(false);
        setRecollecting(false);
    }, [stopDetailPolling, stopPolling]);

    // A planning turn is still running server-side for conversation `id`
    // (its stream closed on the hard timeout, the connection dropped, or a
    // reload found it in flight): show the pending row and re-fetch the
    // detail every 5s until the assistant turn lands, then adopt it.
    const startDetailRefetch = useCallback(
        (id: number) => {
            setAwaitingReply(true);
            stopDetailPolling();
            const generation = detailPollGenerationRef.current;
            const startedAt = Date.now();
            const refetch = async () => {
                if (generation !== detailPollGenerationRef.current) return;
                try {
                    const again = await fetch(`${BASE_URL}/generate/conversations/${id}`, {
                        credentials: 'include',
                    });
                    if (generation !== detailPollGenerationRef.current) return;
                    if (again.ok) {
                        const fresh = (await again.json()) as GenerateConversationDetail;
                        if (generation !== detailPollGenerationRef.current) return;
                        if (!fresh.in_flight) {
                            setMessages(fresh.messages ?? []);
                            setConversationStatus(fresh.status);
                            if (fresh.status === 'plan_proposed' && fresh.plan) {
                                setProposedPlan(fresh.plan);
                                setPlanDismissed(false);
                                setSourcesConfirmed(false);
                            }
                            setAwaitingReply(false);
                            return;
                        }
                    }
                } catch {
                    // Keep waiting; the next tick retries.
                }
                if (Date.now() - startedAt > 15 * 60_000) {
                    setAwaitingReply(false);
                    return;
                }
                detailPollTimerRef.current = setTimeout(refetch, 5_000);
            };
            detailPollTimerRef.current = setTimeout(refetch, 5_000);
        },
        [stopDetailPolling],
    );

    const loadConversation = useCallback(
        async (id: number) => {
            // resetConversation also bumps turnGenerationRef, so an SSE turn
            // still streaming for the previous conversation goes stale here.
            resetConversation();
            const load = ++loadGenerationRef.current;
            setLoadingConversation(true);
            try {
                const r = await fetch(`${BASE_URL}/generate/conversations/${id}`, {
                    credentials: 'include',
                });
                if (!r.ok) throw new Error(`load conversation: ${r.status}`);
                const data = (await r.json()) as GenerateConversationDetail;
                // A newer click (or a reset) superseded this load: drop it.
                if (load !== loadGenerationRef.current) return;
                setConversationId(data.id);
                setMessages(data.messages ?? []);
                const lastUser = [...(data.messages ?? [])]
                    .reverse()
                    .find((m) => m.role === 'user');
                lastUserTextRef.current = lastUser?.text ?? '';
                setConversationStatus(data.status);
                if (data.status === 'plan_proposed' && data.plan) {
                    setProposedPlan(data.plan);
                }
                if (data.in_flight) {
                    // The agent is still working on the last message (its
                    // stream closed on a timeout or a lost connection): the
                    // stored plan, if any, may be about to be replaced, so
                    // the card waits with the composer.
                    setProposedPlan(null);
                    startDetailRefetch(id);
                }
                if (BUILD_STATUSES.includes(data.status)) {
                    // A conversation loaded already-terminal shouldn't re-toast;
                    // the first immediate poll fills in slug/counters. The
                    // suppress flag also covers a conversation whose detail
                    // still says 'approved'/'building' but whose first status
                    // response already reports a terminal state.
                    terminalToastShownRef.current =
                        data.status === 'built' || data.status === 'build_failed';
                    startPolling(data.id, { suppressInitialTerminalToast: true });
                }
            } catch (err) {
                if (load !== loadGenerationRef.current) return;
                showToast({
                    title: 'Could not load conversation',
                    description: err instanceof Error ? err.message : String(err),
                    variant: 'error',
                });
            } finally {
                if (load === loadGenerationRef.current) setLoadingConversation(false);
            }
        },
        [resetConversation, showToast, startDetailRefetch, startPolling],
    );

    // Append the assistant turn that closes a failed stream: whatever text
    // streamed (or the server's salvaged partial), the sources it read,
    // and the error marker that renders as the inline card with actions.
    const recordFailedTurn = (
        error: GenerateTurnError,
        partialFromServer?: string,
        sources?: GenerateSource[],
    ) => {
        const text = (streamedRef.current || partialFromServer || '').trim();
        streamedRef.current = '';
        setStreamingText('');
        updateActivity(
            activityRef.current.map((a) =>
                a.status === 'running' ? { ...a, status: 'error' } : a,
            ),
        );
        // The inline card is the persistent surface; this line lets support
        // correlate with the app-server log for the same conversation.
        console.error('[generate] turn failed', {
            conversationId,
            code: error.code,
            status: error.status,
            message: error.message,
        });
        setMessages((prev) => [
            ...prev,
            {
                role: 'assistant',
                text,
                error,
                sources: sources ?? sourcesFromActivity(activityRef.current),
            },
        ]);
    };

    const handleSend = async (textOverride?: string) => {
        const text = (textOverride ?? input).trim();
        if (!text || isStreaming || awaitingReply) return;
        // This turn owns the stream until the generation moves on
        // (another send, resetConversation, or loadConversation).
        const turn = ++turnGenerationRef.current;
        const controller = new AbortController();
        abortRef.current?.abort();
        abortRef.current = controller;
        lastUserTextRef.current = text;
        setInput('');
        setMessages((prev) => [...prev, { role: 'user', text }]);
        setIsStreaming(true);
        setStreamingText('');
        updateActivity([]);
        setRetryNotice(null);
        // A new turn invalidates the rendered approval card — the server
        // may commit a different plan during this turn, and the Approve
        // endpoint always runs the stored one. If the agent re-proposes,
        // the fresh card arrives in this turn's done payload.
        setProposedPlan(null);
        setPlanDismissed(false);
        setSourcesConfirmed(false);
        streamedRef.current = '';
        try {
            let id = conversationId;
            if (id == null) {
                // Lazily create the conversation on the first message.
                const created = await fetch(`${BASE_URL}/generate/conversations`, {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({}),
                    signal: controller.signal,
                });
                if (!created.ok) {
                    const errorData = await created.json().catch(() => null);
                    throw new Error(
                        typeof errorData?.detail === 'string'
                            ? errorData.detail
                            : `create conversation: ${created.status}`,
                    );
                }
                const data = (await created.json()) as GenerateConversationCreated;
                if (turn !== turnGenerationRef.current) return;
                id = data.conversation_id;
                setConversationId(id);
                void refreshConversations();
            }
            const resp = await fetch(
                `${BASE_URL}/generate/conversations/${id}/messages`,
                {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ message: text }),
                    signal: controller.signal,
                },
            );
            if (resp.status === 501) {
                const errorData = await resp.json().catch(() => null);
                setNotSupported(true);
                recordFailedTurn({
                    code: 'not_supported',
                    message:
                        typeof errorData?.detail === 'string'
                            ? errorData.detail
                            : 'Generate needs a tool-capable chat provider on this deployment.',
                    recoverable: false,
                    status: 501,
                });
                return;
            }
            if (!resp.ok || !resp.body) {
                const errorData = await resp.json().catch(() => null);
                const detail = errorData?.detail;
                if (
                    resp.status === 409 &&
                    detail &&
                    typeof detail === 'object' &&
                    detail.code === 'turn_in_flight'
                ) {
                    // The previous turn is still running server-side: the
                    // message was not accepted, so withdraw the optimistic
                    // bubble, give the text back, and wait for that reply.
                    if (turn !== turnGenerationRef.current) return;
                    setMessages((prev) =>
                        prev.length && prev[prev.length - 1].role === 'user'
                            ? prev.slice(0, -1)
                            : prev,
                    );
                    setInput((prev) => (prev.trim() ? prev : text));
                    if (id != null) startDetailRefetch(id);
                    return;
                }
                throw new Error(
                    typeof detail === 'string'
                        ? detail
                        : typeof detail?.message === 'string'
                          ? detail.message
                          : `message: ${resp.status}`,
                );
            }
            if (turn !== turnGenerationRef.current) return;
            const outcome = await readSseStream<GenerateDonePayload>(resp, {
                onToolEvent: (name, preview) => {
                    if (turn !== turnGenerationRef.current) return;
                    if (!name) return; // tool_end is handled by onToolEnd
                    // A tool call ends a paragraph of narration (the server
                    // persists the same break, so reload matches the stream).
                    if (streamedRef.current && !streamedRef.current.endsWith('\n')) {
                        streamedRef.current += '\n\n';
                        setStreamingText(streamedRef.current);
                    }
                    const row: GenerateActivity = {
                        id: ++activityIdRef.current,
                        tool: name,
                        label: activityLabel(name, preview),
                        preview,
                        url: activityUrl(name, preview),
                        status: 'running',
                    };
                    updateActivity([...activityRef.current, row]);
                },
                onToolEnd: (payload) => {
                    if (turn !== turnGenerationRef.current) return;
                    // Close the most recent running row for this tool.
                    const rows = activityRef.current;
                    for (let i = rows.length - 1; i >= 0; i -= 1) {
                        const row = rows[i];
                        if (row.status === 'running' && row.tool === payload.name) {
                            const next = rows.slice();
                            next[i] = { ...row, status: payload.ok ? 'done' : 'error' };
                            updateActivity(next);
                            return;
                        }
                    }
                },
                onRetry: (payload) => {
                    if (turn !== turnGenerationRef.current) return;
                    setRetryNotice(
                        `The AI provider is busy — retrying (attempt ${payload.attempt})…`,
                    );
                },
                onTextDelta: (chunk) => {
                    if (turn !== turnGenerationRef.current) return;
                    setRetryNotice(null);
                    streamedRef.current += chunk;
                    setStreamingText(streamedRef.current);
                },
                onDone: (result) => {
                    if (turn !== turnGenerationRef.current) return;
                    // Against a server that sends no sources list, keep the
                    // pages the activity log saw rather than losing them.
                    const sources =
                        result.sources ?? sourcesFromActivity(activityRef.current);
                    streamedRef.current = '';
                    setStreamingText('');
                    updateActivity([]);
                    setRetryNotice(null);
                    setMessages((prev) => [
                        ...prev,
                        {
                            role: 'assistant',
                            text: result.answer,
                            sources,
                            stop: result.stop,
                        },
                    ]);
                    setConversationStatus(result.conversation_status);
                    // Merge by provider: a new turn's payload adds or
                    // refreshes requests but never drops ones the user
                    // hasn't answered yet (replying first used to make
                    // them vanish). Providers already stored stay out.
                    setPendingCredentials((prev) => {
                        const merged = [...prev];
                        for (const cred of result.pending_credentials ?? []) {
                            const at = merged.findIndex(
                                (c) => c.provider === cred.provider,
                            );
                            if (at >= 0) merged[at] = cred;
                            else merged.push(cred);
                        }
                        return merged.filter(
                            (c) =>
                                !storedCredentialsRef.current.includes(
                                    c.provider,
                                ),
                        );
                    });
                    if (result.proposed_plan) {
                        setProposedPlan(result.proposed_plan);
                        setPlanDismissed(false);
                        setSourcesConfirmed(false);
                        void refreshConversations();
                    } else if (result.conversation_status !== 'plan_proposed') {
                        // The server dropped the plan (back to scoping).
                        setProposedPlan(null);
                    }
                },
                onError: (message, status, payload?: SseErrorPayload) => {
                    if (turn !== turnGenerationRef.current) return;
                    const detail = (payload ?? {}) as GenerateErrorPayload;
                    if (status === 501 || detail.code === 'not_supported') {
                        setNotSupported(true);
                    }
                    recordFailedTurn(
                        {
                            code: detail.code ?? 'agent_error',
                            message: message || 'The agent stopped without a reply.',
                            recoverable: detail.recoverable !== false,
                            status,
                        },
                        detail.partial_answer,
                        detail.sources,
                    );
                    if (
                        (detail.code === 'timeout' || detail.code === 'turn_in_flight') &&
                        id != null
                    ) {
                        // The turn is still running server-side — keep the
                        // composer closed and pick the reply up when it lands.
                        startDetailRefetch(id);
                    }
                    showToast({
                        title: 'Generate error',
                        description: message,
                        variant: 'error',
                    });
                },
            });
            if (turn !== turnGenerationRef.current) return;
            if (outcome === 'ended') {
                // The body closed with neither done nor error: a proxy
                // timeout or dropped connection. The turn keeps running
                // server-side, so say so and wait for its reply.
                const error = connectionLostError();
                recordFailedTurn(error);
                if (id != null) startDetailRefetch(id);
                showToast({
                    title: 'Connection lost',
                    description: error.message,
                    variant: 'error',
                });
            }
        } catch (err) {
            if (turn === turnGenerationRef.current) {
                const message = err instanceof Error ? err.message : String(err);
                // Mid-stream network failure or a rejected request: keep
                // whatever streamed, and explain inline with a Retry.
                recordFailedTurn({
                    code: 'message_failed',
                    message: streamedRef.current
                        ? `The connection failed while the agent was replying (${message}).`
                        : `Your message did not reach the agent (${message}).`,
                    recoverable: true,
                });
                showToast({
                    title: 'Message failed',
                    description: message,
                    variant: 'error',
                });
            }
        } finally {
            // A stale turn's cleanup must not clobber the state of the
            // conversation the user has since switched to.
            if (turn === turnGenerationRef.current) {
                setIsStreaming(false);
                setRetryNotice(null);
            }
        }
    };

    const handleCredentialSubmit = async (cred: GeneratePendingCredential) => {
        if (conversationId == null) return;
        const secret = credentialDrafts[cred.provider];
        if (!secret) return;
        setCredentialSubmitting(cred.provider);
        try {
            const r = await fetch(
                `${BASE_URL}/generate/conversations/${conversationId}/credentials`,
                {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        provider: cred.provider,
                        kind: cred.kind,
                        secret,
                    }),
                },
            );
            if (!r.ok) {
                const errorData = await r.json().catch(() => null);
                throw new Error(
                    typeof errorData?.detail === 'string'
                        ? errorData.detail
                        : `credentials: ${r.status}`,
                );
            }
            // Drop the secret from state the moment it is stored.
            setCredentialDrafts((prev) => {
                const next = { ...prev };
                delete next[cred.provider];
                return next;
            });
            setPendingCredentials((prev) =>
                prev.filter((c) => c.provider !== cred.provider),
            );
            if (!storedCredentialsRef.current.includes(cred.provider)) {
                storedCredentialsRef.current = [
                    ...storedCredentialsRef.current,
                    cred.provider,
                ];
            }
            setStoredCredentials((prev) =>
                prev.includes(cred.provider) ? prev : [...prev, cred.provider],
            );
        } catch (err) {
            showToast({
                title: 'Could not store credential',
                description: err instanceof Error ? err.message : String(err),
                variant: 'error',
            });
        } finally {
            setCredentialSubmitting(null);
        }
    };

    const handleApprove = async () => {
        // Never approve while a turn is streaming or still running on the
        // server: it executes the STORED plan, which that turn may be
        // about to replace.
        if (conversationId == null || approving || isStreaming || awaitingReply) return;
        setApproving(true);
        try {
            const r = await fetch(
                `${BASE_URL}/generate/conversations/${conversationId}/approve`,
                {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({}),
                },
            );
            if (r.status === 409) {
                const errorData = await r.json().catch(() => null);
                const detail = errorData?.detail;
                if (detail && typeof detail === 'object' && detail.code === 'turn_in_flight') {
                    // The stored plan may be about to change: wait for the
                    // running turn instead of executing a plan mid-replace.
                    setProposedPlan(null);
                    startDetailRefetch(conversationId);
                }
                showToast({
                    title: 'Cannot approve',
                    description:
                        typeof detail === 'string'
                            ? detail
                            : typeof detail?.message === 'string'
                              ? detail.message
                              : 'No approvable plan on this conversation.',
                    variant: 'error',
                });
                return;
            }
            if (!r.ok) throw new Error(`approve: ${r.status}`);
            // {dataset_id, slug, job_id} — the status poll re-reads all of it.
            await r.json().catch(() => null);
            terminalToastShownRef.current = false;
            setProposedPlan(null);
            setPendingCredentials([]);
            setConversationStatus('approved');
            startPolling(conversationId);
            void refreshConversations();
        } catch (err) {
            showToast({
                title: 'Approve failed',
                description: err instanceof Error ? err.message : String(err),
                variant: 'error',
            });
        } finally {
            setApproving(false);
        }
    };

    const handleCancel = async () => {
        if (conversationId == null || cancelRequested) return;
        setCancelRequested(true);
        try {
            const r = await fetch(
                `${BASE_URL}/generate/conversations/${conversationId}/cancel`,
                {
                    method: 'POST',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({}),
                },
            );
            if (!r.ok) throw new Error(`cancel: ${r.status}`);
            showToast({
                title: 'Cancelling',
                description:
                    'Collection stops at the next batch boundary; already-collected items are kept.',
            });
        } catch (err) {
            setCancelRequested(false);
            showToast({
                title: 'Cancel failed',
                description: err instanceof Error ? err.message : String(err),
                variant: 'error',
            });
        }
    };

    // Failed build → POST /dataset/{id}/reprocess re-enqueues the
    // collection (the generate branch of reprocess), then poll again.
    const handleRecollect = async () => {
        const datasetId = buildStatus?.dataset_id;
        if (conversationId == null || datasetId == null || recollecting) return;
        setRecollecting(true);
        try {
            const r = await fetch(`${BASE_URL}/dataset/${datasetId}/reprocess`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            });
            if (!r.ok) {
                const errorData = await r.json().catch(() => null);
                throw new Error(
                    typeof errorData?.detail === 'string'
                        ? errorData.detail
                        : `reprocess: ${r.status}`,
                );
            }
            terminalToastShownRef.current = false;
            setCancelRequested(false);
            setBuildStatus(null);
            setConversationStatus('approved');
            startPolling(conversationId);
        } catch (err) {
            showToast({
                title: 'Re-collect failed',
                description: err instanceof Error ? err.message : String(err),
                variant: 'error',
            });
        } finally {
            setRecollecting(false);
        }
    };

    // DELETE /generate/conversations/{id}: the transcript and any stored
    // credentials go; a dataset the conversation built stays on the home
    // screen. Deleting the open conversation resets the panel.
    const handleDeleteConversation = async (id: number) => {
        if (deletingId != null) return;
        setDeletingId(id);
        try {
            const r = await fetch(`${BASE_URL}/generate/conversations/${id}`, {
                method: 'DELETE',
                credentials: 'include',
            });
            if (!r.ok) {
                const errorData = await r.json().catch(() => null);
                const detail = errorData?.detail;
                throw new Error(
                    typeof detail === 'string'
                        ? detail
                        : typeof detail?.message === 'string'
                          ? detail.message
                          : `delete: ${r.status}`,
                );
            }
            setConversations((prev) => prev.filter((c) => c.id !== id));
            if (id === conversationId) resetConversation();
            showToast({
                title: 'Conversation deleted',
                description: 'Any dataset it built stays on your home screen.',
            });
        } catch (err) {
            showToast({
                title: 'Could not delete conversation',
                description: err instanceof Error ? err.message : String(err),
                variant: 'error',
            });
        } finally {
            setDeletingId(null);
            setConfirmDeleteId(null);
        }
    };

    if (!generateAvailable) {
        return (
            <div className="flex flex-col">
                <UploadHeader
                    icon="asterisk"
                    title="Generate a Dataset"
                    subtitle="Describe the data you want; an agent scopes real sources and collects them for you"
                />
                <div className="border-[1.5px] border-custom-gray-300 border-solid my-3" />
                <div className="pb-12 px-12 pt-6">
                    <p className="text-custom-gray-200 text-sm max-w-xl mx-auto text-center m-0">
                        Generate is not available on this deployment. It needs a
                        tool-capable chat provider, at least one generate worker,
                        and a configured collector registry — ask your
                        administrator to enable it.
                    </p>
                </div>
            </div>
        );
    }

    const inBuildMode =
        conversationStatus != null && BUILD_STATUSES.includes(conversationStatus);
    // Chat mode (scoping / plan review, or a fresh panel): the fixed-height
    // layout applies; build and dataset-deleted views size to their content.
    const chatMode = conversationStatus !== 'dataset_deleted' && !inBuildMode;
    const datasetStatus = buildStatus?.dataset_status ?? null;
    const datasetSlug = buildStatus?.dataset_slug ?? null;
    const jobs = buildStatus?.jobs ?? null;
    const isCollecting =
        datasetStatus === 'processing' || datasetStatus === 'updating';
    const rootFailure = buildStatus?.root_failure ?? null;
    const buildFailureDetail =
        (rootFailure && `${rootFailure.kind}: ${rootFailure.error}`) ||
        buildStatus?.partial?.reason ||
        jobs?.recent_failures?.find((f) => f.error)?.error ||
        null;
    // "embed: 2 running · 10 queued" — which pipeline stage is active, from
    // the per-kind job counts, so a post-collection wait is not anonymous.
    const activeStages = Object.entries(jobs?.counts ?? {})
        .map(([kind, states]) => ({
            kind,
            running: states.running ?? 0,
            queued: states.queued ?? 0,
        }))
        .filter((s) => s.running > 0 || s.queued > 0)
        .sort((a, b) => b.running - a.running || b.queued - a.queued);
    const waitingForWorker =
        isCollecting && (jobs?.running ?? 0) === 0 && (jobs?.queued ?? 0) > 0;
    const isHttpUrl = (u: unknown): u is string =>
        typeof u === 'string' && /^https?:\/\//i.test(u);
    const sourceParamUrls = (source: { params?: Record<string, unknown> }): string[] => {
        const raw = source.params?.urls;
        const list = Array.isArray(raw) ? raw : [];
        const single = source.params?.url;
        return [...list, ...(single != null ? [single] : [])].filter(isHttpUrl);
    };
    // Every page the plan names — provenance plus each source's own target
    // URLs — so the user can open and confirm each one before approving.
    const planSourceUrls = Array.from(
        new Set([
            ...(proposedPlan?.provenance?.sample_urls ?? []).filter(isHttpUrl),
            ...(proposedPlan?.sources ?? []).flatMap(sourceParamUrls),
        ]),
    );
    const needsSourceConfirmation = planSourceUrls.length > 0;

    const errorActions = {
        onRetry: () => {
            if (awaitingReply || isStreaming) return;
            if (lastUserTextRef.current) void handleSend(lastUserTextRef.current);
        },
        onReload:
            conversationId != null
                ? () => {
                      if (conversationId != null) void loadConversation(conversationId);
                  }
                : undefined,
        onNewConversation: resetConversation,
        busy: isStreaming || awaitingReply,
    };

    return (
        <div className="flex flex-col">
            <UploadHeader
                icon="asterisk"
                title="Generate a Dataset"
                subtitle="Describe the data you want; an agent scopes real sources and collects them for you"
            />

            <div className="border-[1.5px] border-custom-gray-300 border-solid my-3" />

            <div className="pb-12 px-12">
                <div
                    className={classNames(
                        'flex flex-col max-w-xl mx-auto gap-6',
                        chatMode && CHAT_PANEL_HEIGHT_CLASS,
                    )}
                    data-testid="generate-panel"
                >
                    {notSupported && (
                        <div className="bg-red-900/20 border border-red-500 rounded-lg p-4">
                            <div className="flex items-center">
                                <Icon
                                    name="close"
                                    size={20}
                                    className="text-red-400 mr-3"
                                />
                                <span className="text-red-400">
                                    Generate needs a tool-capable chat provider on
                                    this deployment
                                </span>
                            </div>
                        </div>
                    )}

                    {(conversations.length > 0 || conversationId != null) && (
                        <div className="flex flex-col gap-2">
                            <div className="flex items-center justify-between">
                                <span className="text-custom-gray-200 text-xs uppercase tracking-wide">
                                    Recent conversations
                                </span>
                                {conversationId != null && (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            // Guarded even though disabled:
                                            // switching away mid-stream would
                                            // orphan the in-flight turn.
                                            if (isStreaming) return;
                                            resetConversation();
                                        }}
                                        disabled={isStreaming}
                                        className={classNames(
                                            'text-custom-blue-400 text-xs underline bg-transparent border-none p-0',
                                            isStreaming
                                                ? 'opacity-50 cursor-not-allowed'
                                                : 'cursor-pointer',
                                        )}
                                    >
                                        New conversation
                                    </button>
                                )}
                            </div>
                            <div className="flex flex-col gap-2 max-h-[172px] overflow-y-auto pr-0.5 shrink-0">
                                {conversations
                                    .slice(0, MAX_LISTED_CONVERSATIONS)
                                    .map((conversation) => {
                                        const busy = isStreaming || loadingConversation;
                                        const confirming = confirmDeleteId === conversation.id;
                                        const deleting = deletingId === conversation.id;
                                        const title = conversation.title || 'Untitled';
                                        return (
                                            <div
                                                key={conversation.id}
                                                className={classNames(
                                                    'flex items-center gap-2 bg-gray-800 border border-solid rounded-lg pl-3 pr-1.5 py-1.5 transition',
                                                    busy
                                                        ? 'opacity-50'
                                                        : 'hover:border-custom-gray-200',
                                                    conversation.id === conversationId
                                                        ? 'border-custom-blue-400'
                                                        : 'border-custom-gray-300',
                                                )}
                                                data-testid="conversation-row"
                                            >
                                                <button
                                                    type="button"
                                                    onClick={() => {
                                                        if (busy) return;
                                                        void loadConversation(conversation.id);
                                                    }}
                                                    disabled={busy}
                                                    className={classNames(
                                                        'flex-1 min-w-0 flex items-center justify-between gap-3 text-left bg-transparent border-none p-0',
                                                        busy ? 'cursor-not-allowed' : 'cursor-pointer',
                                                    )}
                                                >
                                                    <span className="text-white text-sm truncate">
                                                        {title}
                                                    </span>
                                                    {!confirming && (
                                                        <span className="text-custom-gray-200 text-xs shrink-0">
                                                            {relativeTime(conversation.updated_at)}
                                                        </span>
                                                    )}
                                                </button>
                                                {confirming ? (
                                                    <span className="flex items-center gap-1 shrink-0 text-xs">
                                                        <span className="text-custom-gray-200">
                                                            Delete this chat?
                                                        </span>
                                                        <Button
                                                            size="small"
                                                            onClick={() =>
                                                                void handleDeleteConversation(
                                                                    conversation.id,
                                                                )
                                                            }
                                                            disabled={deleting}
                                                            className="px-2 py-0.5 text-xs"
                                                        >
                                                            {deleting ? 'Deleting…' : 'Delete'}
                                                        </Button>
                                                        <Button
                                                            size="small"
                                                            variant="outline"
                                                            onClick={() => setConfirmDeleteId(null)}
                                                            disabled={deleting}
                                                            className="px-2 py-0.5 text-xs"
                                                        >
                                                            Keep
                                                        </Button>
                                                    </span>
                                                ) : (
                                                    <button
                                                        type="button"
                                                        aria-label={`Delete conversation “${title}”`}
                                                        title="Delete this conversation"
                                                        onClick={() => {
                                                            if (busy || deletingId != null) return;
                                                            setConfirmDeleteId(conversation.id);
                                                        }}
                                                        disabled={busy || deletingId != null}
                                                        className={classNames(
                                                            'shrink-0 flex items-center justify-center rounded p-1 bg-transparent border-none text-custom-gray-200 hover:text-red-400 hover:bg-white/5',
                                                            busy || deletingId != null
                                                                ? 'cursor-not-allowed'
                                                                : 'cursor-pointer',
                                                        )}
                                                    >
                                                        <Icon name="remove" size={14} />
                                                    </button>
                                                )}
                                            </div>
                                        );
                                    })}
                            </div>
                        </div>
                    )}

                    {conversationStatus === 'dataset_deleted' ? (
                        // Terminal: the dataset behind this conversation was
                        // deleted — no composer (every send would 409) and no
                        // polling; offer a fresh start instead.
                        <div className="flex flex-col gap-4">
                            <div className="bg-red-900/20 border border-red-500 rounded-lg p-4">
                                <span className="text-red-400 text-sm">
                                    This dataset was deleted. The conversation
                                    is closed — start a new one to collect
                                    again.
                                </span>
                            </div>
                            <Button
                                onClick={resetConversation}
                                className="w-fit px-4 py-2 text-sm"
                            >
                                New conversation
                            </Button>
                        </div>
                    ) : inBuildMode ? (
                        <div className="flex flex-col gap-4">
                            <div className="flex items-center gap-3">
                                <span
                                    className={classNames(
                                        'rounded-full px-3 py-1 text-xs font-medium',
                                        {
                                            'bg-custom-blue-500/20 text-custom-blue-400':
                                                isCollecting,
                                            'bg-green-900/40 text-green-400':
                                                datasetStatus === 'complete',
                                            'bg-red-900/40 text-red-400':
                                                datasetStatus === 'error',
                                            'bg-custom-gray-600 text-custom-gray-200':
                                                !isCollecting &&
                                                datasetStatus !== 'complete' &&
                                                datasetStatus !== 'error',
                                        },
                                    )}
                                >
                                    {datasetStatus ?? conversationStatus}
                                </span>
                                {(isCollecting || buildStatus == null) && (
                                    <Icon
                                        name="loading"
                                        size={16}
                                        className="animate-spin text-custom-gray-200"
                                    />
                                )}
                            </div>

                            {jobs && (
                                <div className="flex gap-4 text-sm text-custom-gray-200">
                                    <span>queued {jobs.queued ?? 0}</span>
                                    <span>running {jobs.running ?? 0}</span>
                                    <span>done {jobs.done ?? 0}</span>
                                    <span
                                        className={
                                            jobs.failed ? 'text-red-400' : undefined
                                        }
                                    >
                                        failed {jobs.failed ?? 0}
                                    </span>
                                </div>
                            )}

                            {waitingForWorker && (
                                <span className="text-custom-gray-200 text-sm">
                                    Waiting for a worker to pick up the next job… If
                                    this never advances, the deployment may have no
                                    worker running.
                                </span>
                            )}

                            {isCollecting && activeStages.length > 0 && (
                                <span
                                    className="text-custom-gray-200 text-sm"
                                    data-testid="build-stages"
                                >
                                    {activeStages
                                        .map(
                                            (s) =>
                                                `${s.kind}: ${[
                                                    s.running ? `${s.running} running` : null,
                                                    s.queued ? `${s.queued} queued` : null,
                                                ]
                                                    .filter(Boolean)
                                                    .join(', ')}`,
                                        )
                                        .join(' · ')}
                                </span>
                            )}

                            {buildStatus?.collected != null && (
                                <span className="text-white text-sm">
                                    {buildStatus.collected.toLocaleString()} items
                                    collected
                                </span>
                            )}

                            {buildStatus?.skipped_urls ? (
                                <span className="text-yellow-400 text-sm">
                                    {buildStatus.skipped_urls.toLocaleString()} of the
                                    plan&apos;s pages could not be read (PDF, blocked,
                                    or empty) and were skipped.
                                </span>
                            ) : null}

                            {buildStatus?.partial && (
                                <span className="text-yellow-400 text-sm">
                                    Partial: {buildStatus.partial.reason}
                                </span>
                            )}

                            {datasetStatus === 'error' && (
                                <div className="bg-red-900/20 border border-red-500 rounded-lg p-4 flex flex-col gap-2">
                                    <span className="text-red-400 text-sm font-medium">
                                        The build failed.
                                    </span>
                                    {buildFailureDetail && (
                                        <span className="text-white text-sm whitespace-pre-wrap break-words">
                                            {buildFailureDetail}
                                        </span>
                                    )}
                                    <span className="text-custom-gray-200 text-sm">
                                        Re-collect runs the approved plan again; or
                                        start a new conversation with a different
                                        plan.
                                    </span>
                                    <div className="flex gap-2">
                                        <Button
                                            size="small"
                                            onClick={() => void handleRecollect()}
                                            disabled={recollecting}
                                            className="px-3"
                                        >
                                            {recollecting ? 'Re-collecting…' : 'Re-collect'}
                                        </Button>
                                        <Button
                                            size="small"
                                            variant="outline"
                                            onClick={resetConversation}
                                            className="px-3"
                                        >
                                            New conversation
                                        </Button>
                                    </div>
                                </div>
                            )}

                            {datasetStatus === 'complete' && datasetSlug && (
                                <Link
                                    href={`/${datasetSlug}`}
                                    className="bg-custom-blue-500 text-white rounded-lg py-3 text-center text-base font-medium no-underline hover:brightness-110 transition"
                                >
                                    Open your map →
                                </Link>
                            )}

                            {isCollecting && (
                                <Button
                                    variant="outline"
                                    onClick={() => void handleCancel()}
                                    disabled={cancelRequested}
                                    className="w-fit px-4 py-2 text-sm"
                                >
                                    {cancelRequested
                                        ? 'Cancelling…'
                                        : 'Cancel collection'}
                                </Button>
                            )}
                        </div>
                    ) : (
                        <div className="flex flex-col gap-3 flex-1 min-h-0">
                            <Transcript
                                className="flex-1 min-h-0"
                                messages={messages}
                                streamingText={streamingText}
                                activity={
                                    awaitingReply
                                        ? [
                                              ...activity,
                                              {
                                                  id: -1,
                                                  tool: 'pending',
                                                  label: 'The agent is still working on your last message… this updates automatically.',
                                                  preview: '',
                                                  url: null,
                                                  status: 'running',
                                              },
                                          ]
                                        : activity
                                }
                                retryNotice={retryNotice}
                                errorActions={errorActions}
                            >

                            {storedCredentials.map((provider) => (
                                <span
                                    key={provider}
                                    className="text-green-400 text-sm"
                                >
                                    ✓ credential stored for {provider}
                                </span>
                            ))}

                            {pendingCredentials.map((cred) => (
                                <div
                                    key={`${cred.provider}:${cred.kind}`}
                                    className="bg-gray-800 border border-custom-gray-300 border-solid rounded-lg p-4 flex flex-col gap-2"
                                >
                                    <div className="flex items-center gap-2 text-white text-sm font-medium">
                                        <Icon name="lock" size={16} />
                                        {cred.provider} needs a {cred.kind}
                                    </div>
                                    <span className="text-custom-gray-200 text-xs">
                                        {cred.why}
                                    </span>
                                    <div className="flex gap-2">
                                        <div className="flex-1">
                                            <Input
                                                type="password"
                                                placeholder={`Paste your ${cred.kind}`}
                                                value={
                                                    credentialDrafts[cred.provider] ??
                                                    ''
                                                }
                                                onChange={(e) =>
                                                    setCredentialDrafts((prev) => ({
                                                        ...prev,
                                                        [cred.provider]:
                                                            e.target.value,
                                                    }))
                                                }
                                                autoComplete="new-password"
                                                className="w-full min-w-0"
                                            />
                                        </div>
                                        <Button
                                            size="medium"
                                            onClick={() =>
                                                void handleCredentialSubmit(cred)
                                            }
                                            disabled={
                                                !credentialDrafts[cred.provider] ||
                                                credentialSubmitting ===
                                                    cred.provider
                                            }
                                            className="px-4"
                                        >
                                            {credentialSubmitting === cred.provider
                                                ? 'Submitting…'
                                                : 'Submit'}
                                        </Button>
                                    </div>
                                    <span className="text-custom-gray-200 text-xs">
                                        Encrypted at rest; used only inside the
                                        collection worker; never shown to the agent
                                        or echoed back.
                                    </span>
                                </div>
                            ))}

                            {proposedPlan && !planDismissed && (
                                <div
                                    className="bg-gray-800 border border-custom-blue-400 border-solid rounded-lg p-4 flex flex-col gap-3"
                                    data-testid="approval-card"
                                >
                                    <div className="flex items-center gap-2 text-white font-medium">
                                        <Icon name="document" size={18} />
                                        {proposedPlan.title ||
                                            'Proposed collection plan'}
                                    </div>
                                    {proposedPlan.description && (
                                        <div className="text-custom-gray-200 text-sm break-words">
                                            <Markdown text={proposedPlan.description} />
                                        </div>
                                    )}
                                    {(proposedPlan.sources ?? []).map(
                                        (source, i) => (
                                            <div
                                                key={i}
                                                className="flex flex-wrap items-baseline gap-x-3 gap-y-1 bg-black/40 rounded px-3 py-2 text-sm"
                                            >
                                                <span className="text-white font-medium">
                                                    {source.collector}
                                                </span>
                                                {source.provider && (
                                                    <span className="text-custom-gray-200">
                                                        {source.provider}
                                                    </span>
                                                )}
                                                {source.estimated_items != null && (
                                                    <span className="text-custom-gray-200">
                                                        ~
                                                        {source.estimated_items.toLocaleString()}{' '}
                                                        items
                                                    </span>
                                                )}
                                                {source.estimated_cost_usd !=
                                                    null && (
                                                    <span className="text-custom-gray-200">
                                                        est. $
                                                        {source.estimated_cost_usd.toFixed(
                                                            2,
                                                        )}
                                                    </span>
                                                )}
                                                {typeof source.params?.query ===
                                                    'string' &&
                                                    source.params.query && (
                                                        <span className="text-custom-gray-200 basis-full">
                                                            query: “
                                                            {String(source.params.query)}”
                                                        </span>
                                                    )}
                                                {typeof source.params?.source ===
                                                    'string' &&
                                                    source.params.source && (
                                                        <span className="text-custom-gray-200">
                                                            {String(source.params.source)}
                                                        </span>
                                                    )}
                                                {sourceParamUrls(source).length > 0 && (
                                                    <span className="text-custom-gray-200 basis-full">
                                                        {sourceParamUrls(source).length}{' '}
                                                        page
                                                        {sourceParamUrls(source).length === 1
                                                            ? ''
                                                            : 's'}{' '}
                                                        to fetch (listed below)
                                                    </span>
                                                )}
                                            </div>
                                        ),
                                    )}
                                    {planSourceUrls.length > 0 && (
                                        <div
                                            className="flex flex-col gap-1"
                                            data-testid="plan-sources"
                                        >
                                            <span className="text-custom-gray-200 text-xs">
                                                Pages this plan draws on — open each
                                                one and check it is what you want:
                                            </span>
                                            <ul className="list-none m-0 p-0 flex flex-col gap-1">
                                                {planSourceUrls.map((url) => (
                                                    <li key={url} className="text-xs">
                                                        <a
                                                            href={url}
                                                            {...externalLinkProps}
                                                            className="text-custom-blue-400 underline"
                                                            title={url}
                                                        >
                                                            {shortUrl(url)}
                                                        </a>
                                                    </li>
                                                ))}
                                            </ul>
                                            <label className="flex items-center gap-2 text-white text-xs cursor-pointer mt-1">
                                                <input
                                                    type="checkbox"
                                                    checked={sourcesConfirmed}
                                                    onChange={(e) =>
                                                        setSourcesConfirmed(
                                                            e.target.checked,
                                                        )
                                                    }
                                                />
                                                I have checked these sources
                                            </label>
                                        </div>
                                    )}
                                    <span className="text-custom-gray-200 text-xs">
                                        Refresh:{' '}
                                        {proposedPlan.refresh?.mode === 'live'
                                            ? `live, every ${
                                                  formatInterval(
                                                      proposedPlan.refresh
                                                          .interval_seconds,
                                                  ) || 'sync interval'
                                              }`
                                            : 'one-shot'}
                                    </span>
                                    {proposedPlan.caps && (
                                        <span className="text-custom-gray-200 text-xs">
                                            Caps:{' '}
                                            {[
                                                proposedPlan.caps.max_items != null
                                                    ? `${proposedPlan.caps.max_items.toLocaleString()} items`
                                                    : null,
                                                proposedPlan.caps.max_bytes != null
                                                    ? `${Math.round(
                                                          proposedPlan.caps
                                                              .max_bytes /
                                                              (1024 * 1024),
                                                      )} MB`
                                                    : null,
                                                proposedPlan.caps.max_cost_usd !=
                                                null
                                                    ? `$${proposedPlan.caps.max_cost_usd.toFixed(2)}`
                                                    : null,
                                            ]
                                                .filter(Boolean)
                                                .join(' · ')}
                                        </span>
                                    )}
                                    {proposedPlan.provenance?.tos_note && (
                                        <span className="text-custom-gray-200 text-xs">
                                            Provenance:{' '}
                                            {proposedPlan.provenance.tos_note}
                                        </span>
                                    )}
                                    <span className="text-custom-gray-200 text-xs">
                                        Approving runs the latest stored plan.
                                    </span>
                                    <div className="flex gap-3">
                                        <Button
                                            onClick={() => void handleApprove()}
                                            disabled={
                                                approving ||
                                                isStreaming ||
                                                awaitingReply ||
                                                (needsSourceConfirmation &&
                                                    !sourcesConfirmed)
                                            }
                                            className="flex-1 py-2 text-sm font-medium"
                                        >
                                            {approving ? (
                                                <>
                                                    <Icon
                                                        name="loading"
                                                        size={16}
                                                        className="animate-spin mr-2"
                                                    />
                                                    Approving…
                                                </>
                                            ) : (
                                                'Approve & build'
                                            )}
                                        </Button>
                                        <Button
                                            variant="outline"
                                            onClick={() => setPlanDismissed(true)}
                                            className="py-2 text-sm"
                                        >
                                            Keep refining
                                        </Button>
                                    </div>
                                </div>
                            )}

                            </Transcript>

                            <div className="flex flex-col gap-2 shrink-0">
                                <textarea
                                    placeholder="Describe the dataset you want to collect…"
                                    value={input}
                                    onChange={(e) => setInput(e.target.value)}
                                    onKeyDown={(e) => {
                                        if (e.key === 'Enter' && !e.shiftKey) {
                                            e.preventDefault();
                                            void handleSend();
                                        }
                                    }}
                                    rows={3}
                                    maxLength={20000}
                                    disabled={isStreaming || awaitingReply}
                                    className="bg-gray-800 text-white border border-custom-gray-200 rounded px-3 py-2 text-sm font-sans resize-y"
                                />
                                <Button
                                    onClick={() => void handleSend()}
                                    disabled={!input.trim() || isStreaming || awaitingReply}
                                    className="w-full py-3 text-base font-medium"
                                >
                                    {isStreaming || awaitingReply ? (
                                        <>
                                            <Icon
                                                name="loading"
                                                size={20}
                                                className="animate-spin mr-3"
                                            />
                                            Thinking…
                                        </>
                                    ) : (
                                        <>
                                            <Icon
                                                name="asterisk"
                                                size={16}
                                                className="mr-3"
                                            />
                                            Send
                                        </>
                                    )}
                                </Button>
                            </div>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}

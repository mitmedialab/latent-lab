// Human-readable labels for the Generate agent's activity and outcomes.
// Pure functions so the transcript components (and their tests) stay
// free of network or React state.

import { GenerateActivity, GenerateSource, GenerateTurnError } from '@/types/Generate';

// Raw agent tool names → short verbs for the activity log.
export const TOOL_LABELS: Record<string, string> = {
    list_collectors: 'checking collectors',
    web_search: 'searching the web',
    fetch_url: 'reading a page',
    query_open_dataset: 'sampling open data',
    probe_data_provider: 'probing a provider',
    request_credential: 'requesting a credential',
    propose_plan: 'drafting the plan',
};

export const toolLabel = (name: string): string =>
    TOOL_LABELS[name] ?? name.replace(/_/g, ' ');

/** Compact display form of a URL: no scheme, no trailing slash, middle-
 *  truncated past `max` characters so long paths still show the host. */
export const shortUrl = (url: string, max = 72): string => {
    let out = url.trim().replace(/^https?:\/\//i, '').replace(/\/$/, '');
    if (out.length <= max) return out;
    const head = Math.max(24, Math.floor(max * 0.6));
    const tail = max - head - 1;
    return `${out.slice(0, head)}…${out.slice(out.length - tail)}`;
};

/** One line for the activity log: what the agent is doing right now,
 *  naming the page or query so "reading a page" is never anonymous. */
export const activityLabel = (tool: string, preview: string): string => {
    const p = preview.trim();
    switch (tool) {
        case 'fetch_url':
            return p ? `Reading ${shortUrl(p)}` : 'Reading a page';
        case 'web_search':
            return p ? `Searching the web for “${p}”` : 'Searching the web';
        case 'query_open_dataset':
            return p ? `Sampling open data for “${p}”` : 'Sampling open data';
        case 'probe_data_provider':
            return p ? `Probing ${p}` : 'Probing a data provider';
        case 'request_credential':
            return p ? `Requesting a credential for ${p}` : 'Requesting a credential';
        case 'propose_plan':
            return p ? `Drafting the plan “${p}”` : 'Drafting the plan';
        case 'list_collectors':
            return 'Checking which collectors are available';
        default:
            return toolLabel(tool);
    }
};

/** Only http(s) URLs are ever rendered as links — a model can pass any
 *  string to fetch_url, and the server records the refused ones too. */
export const isHttpUrl = (value: unknown): value is string =>
    typeof value === 'string' && /^https?:\/\//i.test(value.trim());

/** The URL a running activity row should link to, if any. */
export const activityUrl = (tool: string, preview: string): string | null =>
    tool === 'fetch_url' && isHttpUrl(preview) ? preview.trim() : null;

// Titles for the inline error card, by the server's stable error code.
const ERROR_TITLES: Record<string, string> = {
    provider_busy: 'The AI provider is busy',
    provider_auth: 'AI provider configuration problem',
    provider_rejected: 'The AI provider rejected the request',
    not_supported: 'Generate is not available on this deployment',
    timeout: 'Still working in the background',
    turn_in_flight: 'The agent is still working on your previous message',
    connection_lost: 'Connection lost',
    not_found: 'Conversation not found',
    agent_error: 'The agent stopped unexpectedly',
    message_failed: 'Message failed',
};

export const errorTitle = (error: GenerateTurnError): string =>
    ERROR_TITLES[error.code] ?? 'The agent stopped';

/** The error shown when the stream closes with neither `done` nor
 *  `error` — a proxy timeout or dropped connection. The turn keeps
 *  running on the server, so the fix is to reload, not to resend. */
export const connectionLostError = (): GenerateTurnError => ({
    code: 'connection_lost',
    message:
        'The connection dropped before the agent finished. It keeps working on ' +
        'the server — reload this conversation in a moment to see what it found, ' +
        'or send a narrower brief.',
    recoverable: true,
});

/** Fallback consulted-source list built from the activity log, for a
 *  server that sends no `sources` (older builds) or a turn that failed
 *  before the server could report them. */
export const sourcesFromActivity = (items: GenerateActivity[]): GenerateSource[] => {
    const seen = new Set<string>();
    const out: GenerateSource[] = [];
    for (const item of items) {
        if (item.tool === 'fetch_url') {
            const url = item.url ?? (isHttpUrl(item.preview) ? item.preview.trim() : null);
            if (!url || seen.has(url)) continue;
            seen.add(url);
            out.push({ kind: 'page', url, title: null, ok: item.status !== 'error', note: null });
        } else if (item.tool === 'web_search') {
            out.push({ kind: 'search', url: null, title: item.preview, ok: item.status !== 'error', note: null });
        } else if (item.tool === 'query_open_dataset') {
            out.push({ kind: 'open_data', url: null, title: item.preview, ok: item.status !== 'error', note: null });
        }
    }
    return out;
};

/** Short notice under a reply that the agent had to cut short. */
export const truncationNotice = (stop?: string | null): string | null => {
    switch (stop) {
        case 'max_iterations':
            return 'Cut short: this turn used up its tool-call limit.';
        case 'budget_exceeded':
            return 'Cut short: this turn used up its token budget.';
        case 'deadline':
            return 'Cut short: this turn hit its time limit.';
        case 'max_tokens':
            return 'Cut short: the reply hit the length limit — ask the agent to continue.';
        default:
            return null;
    }
};

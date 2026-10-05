// Wire types for the `/generate/*` endpoints — the agentic dataset
// collection surface. Contract: docs/spec-generate-collection.md §4.3
// (SSE vocabulary), §5 (Plan object), §8 (HTTP API).

// `GET /generate/availability` — probed server-side by upload/page.tsx
// (the liveFoldersAvailable pattern) and unauthenticated by design.
export interface GenerateAvailability {
    available: boolean;
    reasons: string[];
}

// `generation_conversation.status` lifecycle (spec §3).
// 'dataset_deleted' is terminal: the built dataset was removed, so the
// conversation can no longer accept messages or approvals.
export type GenerateConversationStatus =
    | 'scoping'
    | 'plan_proposed'
    | 'approved'
    | 'building'
    | 'built'
    | 'build_failed'
    | 'dataset_deleted';

// `GET /generate/conversations` — the resume list.
export interface GenerateConversationSummary {
    id: number;
    title: string | null;
    status: GenerateConversationStatus;
    dataset_id: number | null;
    updated_at: string;
}

// One page / search / open-data sample the agent consulted during a turn
// (spec §4.3). `ok: false` means the tool reported an error and `note`
// carries the one-line reason (robots refusal, HTTP status, missing
// search key) so the user can see why a source was not usable.
export interface GenerateSource {
    kind: 'page' | 'search' | 'open_data';
    url: string | null;
    title: string | null;
    ok: boolean;
    note: string | null;
}

// The error marker of a failed turn. `code` is stable and drives the
// title + actions in the transcript; `message` is written for the user.
export interface GenerateTurnError {
    code: string;
    message: string;
    recoverable?: boolean;
    status?: number;
}

// Why the agent loop ended: 'answered' is the normal case; anything else
// means the reply was cut short (iteration cap, token budget, time limit,
// length limit) and the transcript says so.
export type GenerateStopReason =
    | 'answered'
    | 'max_tokens'
    | 'max_iterations'
    | 'budget_exceeded'
    | 'deadline'
    | string;

export interface GenerateMessage {
    role: 'user' | 'assistant';
    text: string;
    // Assistant turns only.
    sources?: GenerateSource[];
    error?: GenerateTurnError;
    stop?: GenerateStopReason;
}

// `GET /generate/conversations/{id}` — transcript + status + plan.
export interface GenerateConversationDetail {
    id: number;
    title: string | null;
    status: GenerateConversationStatus;
    plan: GeneratePlan | null;
    dataset_id: number | null;
    messages: GenerateMessage[];
    // True while a planning turn is still running server-side (its stream
    // may have closed on the hard timeout); the client shows a pending row
    // and re-fetches until the assistant turn lands.
    in_flight?: boolean;
}

// One entry of the `done` payload's pending-credential list (spec §4.4).
// The client renders a secure form from it; the secret itself only ever
// travels in the POST body of the credentials endpoint.
export interface GeneratePendingCredential {
    provider: string;
    kind: string;
    why: string;
}

// The stored Plan object (spec §5). Fields beyond the identifying ones
// are defensive-optional: the server validated the plan at propose_plan
// time and the client only renders it — it never re-validates.
export interface GeneratePlanSource {
    collector: string;
    provider?: string | null;
    params?: Record<string, unknown>;
    credential_id?: number | null;
    estimated_items?: number | null;
    estimated_cost_usd?: number | null;
}

export interface GeneratePlan {
    title?: string;
    description?: string;
    sources?: GeneratePlanSource[];
    schema_hint?: Record<string, unknown>;
    refresh?: {
        mode?: string;
        interval_seconds?: number;
    };
    caps?: {
        max_items?: number;
        max_bytes?: number;
        max_cost_usd?: number;
    };
    provenance?: {
        tos_note?: string;
        sample_urls?: string[];
    };
}

// The `done` SSE event payload (spec §4.3). Directives — pending
// credentials and a proposed plan — arrive only here, matching the QA
// convention. `sources` is the consulted-source list for this turn;
// `truncated` is true when `stop` is anything but 'answered'.
export interface GenerateDonePayload {
    answer: string;
    conversation_status: GenerateConversationStatus;
    pending_credentials: GeneratePendingCredential[];
    proposed_plan: GeneratePlan | null;
    sources?: GenerateSource[];
    stop?: GenerateStopReason;
    truncated?: boolean;
}

// The `error` SSE event payload (spec §4.3). Everything the transcript
// needs to explain what happened and keep what was salvaged.
export interface GenerateErrorPayload {
    message: string;
    code?: string;
    status?: number;
    recoverable?: boolean;
    partial_answer?: string;
    sources?: GenerateSource[];
}

// One row of the live activity log rendered while a turn streams: what
// the agent is doing right now (and what it just did), with the page URL
// or query so "reading a page" is never anonymous.
export interface GenerateActivity {
    id: number;
    tool: string;
    label: string;
    preview: string;
    url: string | null;
    status: 'running' | 'done' | 'error';
}

// `POST /generate/conversations` response.
export interface GenerateConversationCreated {
    conversation_id: number;
}

// `POST /generate/conversations/{id}/credentials` response — the secret
// is never echoed back.
export interface GenerateCredentialStored {
    credential_id: number;
    provider: string;
}

// `POST /generate/conversations/{id}/approve` response.
export interface GenerateApproveResponse {
    dataset_id: number;
    slug: string;
    job_id: number;
}

// `dataset_job_summary(...)` shape (shared/jobs/status.py) as embedded
// in the status response.
export interface GenerateJobSummary {
    counts?: Record<string, Record<string, number>>;
    queued?: number;
    running?: number;
    failed?: number;
    done?: number;
    recent_failures?: {
        kind: string;
        error: string | null;
        finished_at: string | null;
    }[];
}

// `GET /generate/conversations/{id}/status` — the build-mode poll.
export interface GenerateStatusResponse {
    conversation_status: GenerateConversationStatus;
    dataset_id: number | null;
    dataset_status: string | null;
    dataset_slug: string | null;
    jobs: GenerateJobSummary | null;
    recent_events: {
        type: string;
        payload: Record<string, unknown>;
        seq: number;
    }[];
    collected: number | null;
    partial: { reason: string } | null;
    // The first non-cascade job failure — what actually broke.
    root_failure?: { kind: string; error: string; finished_at?: string | null } | null;
    // Plan URLs the last collection could not read (PDFs, blocked or empty
    // pages); the build completed without them.
    skipped_urls?: number | null;
}

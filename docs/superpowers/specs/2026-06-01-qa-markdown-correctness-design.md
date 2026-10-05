# QA Panel: Markdown Streaming Fix + Correctness Smoke Test

**Date:** 2026-06-01
**Status:** Approved
**Follows:** docs/superpowers/plans/2026-05-28-qa-streaming.md (Tasks 1–10)

---

## Context

Review of the QA streaming feature flagged two issues:

1. **Streaming text has no markdown rendering.** The in-flight bubble (shown while the agent is generating) strips `[[id:N]]`/`[[topic:N]]` markers but renders the remaining string as plain text, so `**bold**` appears literally during streaming. The settled answer uses `renderAnswerWithCitations`, which correctly renders bold, italic, code, and bullets. The streaming state should look the same.

2. **Proactive correctness / hallucination check.** No specific regressions have been observed, but we need positive evidence that the citation gate (`_format_citations`) works and that the agent's answers are grounded.

---

## Problem 1: Streaming Markdown

### Current behaviour

```tsx
{streamingText
    .replace(/\[\[id:\d+\]\]/g, '')
    .replace(/\[\[topic:\d+\]\]/g, '')}
```

Plain string — no formatting applied.

### Fix (Option A — approved)

Call the existing `renderAnswerWithCitations` with the pre-stripped text and empty `[]` arrays for citations and topic refs. Since `byN` / `byTopicN` maps are empty, any residual `[n]` tokens fall through to plain text (safe). `chatOnly`, `isLiveFolder`, and `openDocument` are already in scope.

```tsx
{renderAnswerWithCitations(
    streamingText
        .replace(/\[\[id:\d+\]\]/g, '')
        .replace(/\[\[topic:\d+\]\]/g, ''),
    [],
    [],
    {
        chatOnly,
        isLiveFolder,
        openDocument,
        onCitationClick: undefined,
        onTopicClick: undefined,
        onCiteEvent: () => {},
    }
)}
```

This gives the streaming text bold, italic, code, and bullet rendering with no new code. The `chatOnly` flag is threaded through automatically, so the streaming state respects the same chat-vs-interactive distinction as the settled answer.

**File:** `client/src/components/Qa/index.tsx` (inside the `isGenerating && streamingText` block)

---

## Problem 2: Correctness Smoke Test

### Unit test — `_format_citations` gate

Located in `tests/test_format_citations.py`. Four cases:

| Case | Input | Expected |
|---|---|---|
| Retrieved IDs kept | `[[id:5]]` in answer, `5` in `valid_ids` | `[1]` in output, citation entry present |
| Fabricated IDs dropped | `[[id:999]]` in answer, `999` not in `valid_ids` | marker removed, no citation entry |
| Empty answer | `""` | `""`, empty citations list |
| Multi-citation sentence | `[[id:5]][[id:6]]` in answer, both in `valid_ids` | `[1][2]`, two citation entries in order |

### Manual smoke test protocol

Run against a loaded dataset:

| Question | What to verify |
|---|---|
| *What are the main themes in this collection?* | Answer is synthesized prose, citations `[n]` all map to displayed titles, no phantom numbers |
| *Which document is the most recent?* | `rank_documents_by_field` was called (visible in tool badge during streaming), answer cites the actual top result |
| *What does [specific doc title] say about X?* | `read_document` was called, answer content matches the document |

In all cases: during streaming, bold/italic/bullets render correctly (not as raw markdown syntax).

---

## Scope

- **In scope:** markdown rendering fix (one-liner in `index.tsx`), unit test for citation gate, manual smoke test protocol.
- **Out of scope:** fixing content-level hallucinations (prompt engineering; deferred), automated end-to-end test (requires running backend; deferred).
- **Frontend code review:** separate Task 13 — review the QA diff, apply correctness findings only.

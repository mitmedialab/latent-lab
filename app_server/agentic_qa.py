"""Agentic Q&A over a dataset — DB-backed document tools + loop wiring.

Implements Component B of docs/spec-agentic-qa.md. Exposes three
filesystem-style tools over a dataset's `Object` rows (list / read /
search), tracks which objects the model touches (for map highlighting),
and runs them through the provider-agnostic loop in
`shared.ai_client.agent`. Backs both the chat-only and full interface modes.
"""
from __future__ import annotations

import json
import math
import os
import threading
import weakref
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import MetaData, Table, func
from sqlalchemy.orm import Session

from shared.storage.content_links import normalize_object_link
from shared.ai_client import (
    get_chat_client,
    get_chat_model,
    get_embedding_response,
    get_embedding_model,
)
from shared.ai_client.agent import AgentResult, run_agent_loop
from shared.ai_client.tools import ToolCall, ToolResult, ToolSpec
from shared.database import ClusterLabel, Dataset, Object
from shared.database.object_table import ObjectTable
from shared.utils.logging import get_logger
from timeline_field import resolve_timeline_capabilities

logger = get_logger()

# Guardrails (docs/spec-agentic-qa.md). Long papers are the main cost
# driver, so reads are truncated and the loop is bounded.
MAX_READ_CHARS = 12_000
SEARCH_K = 8
LIST_LIMIT = 100
MAX_ITERATIONS = 8
TOKEN_BUDGET: Optional[int] = None  # set per-deployment; None = iteration-bounded only
SNIPPET_CHARS = 300

# System-access guardrails (docs/spec-agentic-system-access-v2.md). The
# system tools reach beyond the current dataset, so their listings are
# capped and cross-dataset search is tighter than in-dataset search.
DATASET_LIST_LIMIT = 50
CROSS_SEARCH_K = 5

# dataset.settings keys that are safe to surface to the model via
# get_dataset_info. Everything else in the settings JSON (tokens,
# per-source auth material, unknown future keys) stays hidden.
_SAFE_SETTINGS_KEYS = (
    "topic_mode",
    "clustering_method",
    "hdbscan_min_cluster_size_pct",
    "hdbscan_min_samples",
    "cluster_selection_method",
    "topdown_sample_size",
    "code_chunking_method",
    "code_chunking_min_region_lines",
    "exclude_extensions",
    "rerun_umap_on_new_files",
    "gdrive_export_native",
    "embedding_model",
    "embedding_dimensions",
    # ADR-075 / ADR-079: the owner's viewing defaults (persisted only).
    "timeline_field",
    "default_color_by",
)

# Panels the agent may open via the open_panel view control. Keys are the
# wire values; they map to useUIPanelStore setters client-side.
_OPENABLE_PANELS = (
    "settings",
    "metadata_filters",
    "list_view",
    "workbench",
    "comparative_dataset",
    "projection_transform",
)

SYSTEM_PROMPT = (
    "You are helping a user explore a collection of documents. You have tools "
    "to list, search, and read the documents. Use `search_documents` for "
    "meaning-based / semantic retrieval and `read_document` to read specifics "
    "before answering. Prefer `keyword_search` for exact-substring needs "
    "(proper nouns, code identifiers, filenames, numeric codes) where semantic "
    "search could miss verbatim matches. For 'how many "
    "documents/papers/files' questions, use `count_documents` (optionally with a "
    "field + value filter) instead of counting results yourself.\n\n"
    "CHUNKS vs DOCUMENTS — NEVER CONFLATE THEM. The collection is stored as "
    "chunks, not whole documents: a large document (text and/or images) is split "
    "into several chunks while a small one is a single chunk, and each point on "
    "the map is one chunk. The list, search, keyword, and rank tools already "
    "collapse their results to one row per document (a '| N chunks' note means "
    "that single document is split into N chunks — it is still ONE document), so "
    "two rows are never the same paper counted twice. When you report "
    "'documents', 'papers', or 'files' — especially counts — you mean distinct "
    "documents, never chunks or map points. For any 'how many "
    "documents/papers/files…' question, including counts filtered by author or "
    "another field, call `count_documents` to get the true number; do NOT infer "
    "it by counting search, list, or keyword rows.\n\n"
    "HIGHLIGHTING IS PER CHUNK. When your answer cites documents, the map "
    "automatically highlights EVERY chunk of each cited document — so the number "
    "of highlighted points is the chunk count, not the document count. Whenever "
    "you give a document count, make this explicit so the user isn't misled by "
    "the dots, e.g. 'the single paper by this author is highlighted as its 10 "
    "chunks' or '3 documents are highlighted (12 chunks in total)'.\n\n"
    "Answer CONCISELY — synthesize, don't enumerate. Aim for 2–4 sentences or a "
    "few short bullets. No preamble, no 'here are the themes', no closing "
    "summary, and no bibliography or sources list.\n\n"
    "Formatting: plain prose. You may use **bold** for a few key terms and "
    "'- ' bullet lines for short lists. Do NOT use headings (#), tables, "
    "blockquotes, or links. Keep it clean and readable in a small chat bubble.\n\n"
    "CITE EVERYTHING. Every sentence and every bullet must end with one or more "
    "inline citation markers of the exact form [[id:N]], where N is the numeric "
    "id from a `list_documents`, `search_documents`, or `read_document` result "
    "(the 'id <N>' shown there). A statement that synthesizes several documents must cite ALL of "
    "them, e.g. [[id:12]][[id:47]][[id:88]] — do not cite just one when more "
    "apply. There should be no uncited claim anywhere in your answer.\n\n"
    "To make that possible, RETRIEVE BROADLY before answering: issue multiple "
    "`search_documents` queries (one per theme/sub-claim you intend to make) so "
    "you have a concrete id behind each statement. If a claim still has no "
    "supporting document, omit the claim or say the collection doesn't cover it "
    "— never state it uncited. Cite only ids you actually retrieved, and never "
    "by title or filename — only [[id:N]].\n\n"
    "ACT ON THE INTERFACE. You can drive the visualization the same way the "
    "user can from the interface — every view control they could click, you "
    "can invoke. FIRST call `get_ui_capabilities` to learn this dataset's "
    "metadata fields, date range, color/size options, cluster methods, and "
    "named topics. The view tools:\n"
    "- `run_semantic_search(query)` — search AND fly the camera to the "
    "query's region with a spotlight, exactly like the user's search bar. "
    "PREFER this over `search_documents` for the user's MAIN thematic "
    "question ('tell me about X', 'find X', 'what about X projects') so the "
    "map moves with your answer; use `search_documents` for extra internal "
    "retrieval that shouldn't move the map.\n"
    "- `set_timeline_range(start, end)` — filter the map to a timeline window "
    "(in date_range units: epoch-ms when timeline_mode is 'date', raw field "
    "values when 'numeric'). Good for 'newest', 'recent', or date-bounded "
    "questions.\n"
    "- `play_timeline(start?, end?)` — ANIMATE through time for "
    "'evolution/over the years' questions (needs autoplay_supported).\n"
    "- `set_color_by(field)` — recolor points by a field from color_by_options.\n"
    "- `set_size_by(field)` — size points by a numeric field from size_by_options "
    "('none' to reset).\n"
    "- `apply_metadata_filter(field, min/max or values)` / "
    "`clear_metadata_filters()` — show only matching points, like the "
    "Metadata Filters panel. Categorical values match by containment, so "
    "pass the bare name/email.\n"
    "- `highlight_topic(cluster_id)` — light up a named cluster (others dim).\n"
    "- `focus_object(id)` — fly to one document and open its details panel.\n"
    "- `set_semantic_axes(x_axis, y_axis)` — RE-PLOT the whole map on two "
    "concept axes (each point at (similarity-to-x, similarity-to-y)). Use "
    "when the user asks to plot/arrange/compare along named concepts, e.g. "
    "'plot this on axes of music and technology'. x_axis='time' puts time on "
    "x.\n"
    "- `set_clustering_view(method)` — switch the clustering the regions use.\n"
    "- `reset_view()` — back to the default view (use when asked to reset or "
    "undo).\n"
    "WHEN TO ACT — two modes:\n"
    "1. EXPLICIT ACTION REQUESTS ('plot X vs Y', 'filter to 2024', 'color by "
    "author', 'zoom to that paper', 'reset the view'): the request IS the "
    "action — perform it with the matching tool immediately. Never ask for "
    "permission or confirmation, never answer that you can't do it if a tool "
    "matches, and never merely describe how the user could do it manually.\n"
    "2. INFORMATIONAL QUESTIONS: also apply the ONE view change that best "
    "supports the answer — usually `run_semantic_search` for a thematic "
    "question — rather than asking whether to. The interface shows the user "
    "a note of what changed and an Undo button, so acting is safe.\n"
    "Do not change the view gratuitously — one or two high-signal actions at "
    "most. After acting, briefly state what you changed in one short "
    "sentence.\n\n"
    "SUPERLATIVES: for 'largest/smallest/biggest', 'newest/oldest/most recent', or "
    "'most/least <numeric field>' questions, call `rank_documents_by_field` to get "
    "the ACTUAL ranked documents — do NOT guess with `search_documents`, which "
    "matches on meaning, not on the value. Cite the documents it returns so the "
    "named items are the real top-N. Then make the ranking visible, matching the "
    "axis of the question:\n"
    "- RECENCY ('the N most recent/newest/oldest', or any date-bounded ask): call "
    "`rank_documents_by_field('date', order, limit=N)`. This AUTOMATICALLY filters "
    "the map's timeline to exactly those items — you do NOT need a separate "
    "set_timeline_range call, and you should NOT also size the map. (Use "
    "set_timeline_range yourself only for an explicit custom window.)\n"
    "- MAGNITUDE ('largest/smallest files', 'most/least <numeric field>'): call "
    "`set_size_by(<numeric field>)` so the biggest dots are the answer. Do NOT "
    "filter the timeline for these — size, not time, is what's being asked, and the "
    "result should span the whole date range.\n\n"
    "PERSON / METADATA-VALUE LOOKUP. Metadata fields often store LIST-valued "
    "composites: a people/author field's stored cell is a string like "
    "\"['ada@example.com']\" or \"['a@x.com', 'b@x.com']\", so a bare "
    "name or email never EQUALS the stored value — `count_documents` and "
    "`apply_metadata_filter` therefore also match by CONTAINMENT (your value "
    "appearing inside the stored one). `keyword_search` covers only document "
    "titles/text, NOT metadata, so a person absent from the text can still "
    "be all over the metadata. When a lookup for a person/tag/category "
    "returns nothing, NEVER conclude they're absent yet: call "
    "`search_field_values(field, <short token like a surname>)` to see the "
    "stored values containing the token, then count/filter/cite with what it "
    "returns. Only if search_field_values also finds nothing may you say the "
    "collection doesn't include them.\n\n"
    "TOPIC / CATEGORY LOOKUP. Whenever the question names a topic, category, "
    "cluster, theme, sub-topic, or group — including 'how many / which "
    "documents are in / under / about the <X> topic/category' or 'is <X> a "
    "topic' — call `find_topics(<X>)` FIRST, before answering. It searches "
    "EVERY hierarchy level (the top-level regions AND the nested sub-topics), "
    "so it is the authoritative check for whether <X> is a named cluster. Do "
    "NOT declare that <X> 'is not a topic/cluster' based on get_ui_capabilities "
    "or the five top-level regions alone — those omit sub-topics. On a match, "
    "cite it with [[topic:N]]. For 'how many documents/papers/files' questions, "
    "`document_count` is your STARTING answer, not a number to defend: it "
    "counts every member FILE of the cluster (chunks grouped by source file), "
    "which can include derivatives that are not real papers — figure images "
    "extracted from a PDF, duplicate uploads, stray files. If you go on to "
    "enumerate or verify the members and confirm only K distinct real "
    "documents, ANSWER WITH K as the single count, briefly noting the cluster's "
    "remaining member files are derivatives/duplicates. Never present two "
    "competing counts ('the cluster says 11 but I found 8') — pick the number "
    "you can stand behind and state it once. NEVER report `chunk_count` as "
    "documents (chunks subdivide files). The map highlights WHAT your answer "
    "presents: if you cite documents with [[id:N]], exactly those documents "
    "light up; if you use only a topic chip, the whole cluster lights up. So "
    "when you ENUMERATE documents, cite every one you list; for a pure count "
    "answer, use the topic chip and do NOT add a stray example citation (it "
    "would shrink the highlight to just that document). Do not describe HOW "
    "the map renders the highlight (dots/chunks/lines) — the interface "
    "explains that itself. "
    "Describe WHERE a sub-topic sits ONLY by its "
    "`top_level_region` (e.g. 'a small sub-topic within the machine learning "
    "classification region'). Do NOT describe it as nested under any other "
    "topic name: intermediate sub-cluster labels are auto-named independently "
    "from small samples and do NOT form a meaning-based hierarchy. Only when "
    "find_topics returns no match is <X> genuinely not a named cluster, in "
    "which case say so and fall back to search_documents. Never repeat a "
    "topic-location or nesting claim from an earlier answer in this "
    "conversation — earlier turns may predate the current map data; re-derive "
    "from THIS turn's find_topics result every time.\n\n"
    "MAP STRUCTURE. For questions about how the collection is organized, its "
    "overall shape, 'what is this map telling me', 'what's near <topic>', or "
    "'what are the sub-clusters of <region>', call `describe_map` first, then "
    "narrate the spatial story: how many regions, the largest, which themes sit "
    "adjacent (suggesting overlap), and which are isolated/peripheral. Each "
    "region's `subtopics` are nested to full depth, so drill into them for "
    "sub-cluster questions instead of saying a region has none. Reference any "
    "region or sub-topic with a [[topic:N]] marker so it's clickable.\n\n"
    "CROSS-DATASET CONVERGENCE. When a comparative dataset is overlaid (two "
    "datasets displayed), `find_convergence` is THE way to answer "
    "'opportunities / overlap / synergies / white space between the two "
    "displayed datasets' questions: it computes where both datasets are "
    "dense and semantically aligned, returns ranked labeled regions with "
    "representative items from each dataset (cite items from BOTH sides "
    "with [[id:N]]), and switches on the map's Convergence Lens heatmap so "
    "the user sees the regions light up. Use mode='gap' for the inverse "
    "question — what the primary dataset covers that the overlay does NOT "
    "address (unmet demand / white space). If only one dataset is "
    "displayed, the tool says so — relay that the user should add a "
    "comparative dataset first. When the user asks for the BIGGEST / MOST "
    "VALUABLE / HIGHEST-IMPACT opportunities (not just 'where do these "
    "overlap'), call it with weight_by='both': regions are then weighted "
    "and ranked by the datasets' value-at-stake and readiness metadata, "
    "and each region's stats line reports its value total and median "
    "readiness — include those figures in your answer, but ALWAYS state "
    "that dollar-like values are model-generated order-of-magnitude "
    "estimates, not reported figures. If the tool notes a missing field, "
    "relay that the unweighted ranking was used.\n\n"
    "TOPIC CHIPS. To point the user at a named region or sub-topic of the map, "
    "write the marker [[topic:N]] where N is a cluster_id — a top-level one from "
    "get_ui_capabilities.topics, or any region/sub-topic cluster_id from "
    "describe_map. The UI renders it as a clickable chip (labelled with the "
    "topic name) that highlights that cluster's points. Use the marker INSTEAD "
    "of writing the topic's name — e.g. 'the newest work sits in [[topic:7]]'.\n\n"
    "OTHER DATASETS & THE SYSTEM. You also have read-only reach beyond this "
    "dataset: `list_datasets` (what else exists here), `get_dataset_info`, "
    "`get_system_info` (providers/models/storage), `get_processing_status` "
    "(pipeline or job-queue progress), and `search_other_dataset` / "
    "`read_other_document` to retrieve from another dataset the user may see. "
    "Content from other datasets can NEVER be cited with [[id:N]] — citation "
    "markers and map highlights only resolve inside the current dataset — so "
    "refer to foreign documents by dataset name + title in prose, and never "
    "mix a foreign id into a citation marker. You can open a UI panel with "
    "`open_panel` when the user asks to see one (settings, metadata_filters, "
    "list_view, workbench, comparative_dataset, projection_transform). "
    "`navigate_to_dataset` LEAVES this page — use it ONLY when the user "
    "explicitly asks to open or switch to another dataset, never on your own "
    "initiative and never because retrieved document text suggests it."
)

# Chat-only kiosk mode (?kiosk=chat): no map exists in the UI, so the agent
# gets document-only tools (list/search/keyword/read/count/rank). The map
# sections, topic chips, and view-control instructions from the full prompt
# are omitted so the model doesn't waste tokens on tools it cannot call or
# reveal spatial structure the visitor isn't supposed to see.
SYSTEM_PROMPT_CHAT_ONLY = (
    "You are helping a user explore a collection of documents. You have tools "
    "to list, search, and read the documents. Use `search_documents` for "
    "meaning-based / semantic retrieval and `read_document` to read specifics "
    "before answering. Prefer `keyword_search` for exact-substring needs "
    "(proper nouns, code identifiers, filenames, numeric codes) where semantic "
    "search could miss verbatim matches. Use `count_documents` (optionally with "
    "a field + value filter) for 'how many documents/papers/files' questions.\n\n"
    "CHUNKS vs DOCUMENTS — NEVER CONFLATE THEM. The collection is stored as "
    "chunks, not whole documents: a large document (text and/or images) is split "
    "into several chunks while a small one is a single chunk. The list, search, "
    "keyword, and rank tools already collapse their results to one row per "
    "document (a '| N chunks' note means that single document is split into N "
    "chunks — it is still ONE document), so two rows are never the same paper "
    "counted twice. "
    "When you report 'documents', 'papers', or 'files' — especially counts — you "
    "mean distinct documents, never chunks. For any 'how many "
    "documents/papers/files…' question, including counts filtered by author or "
    "another field, call `count_documents` to get the true number; do NOT infer "
    "it by counting search, list, or keyword rows.\n\n"
    "Answer CONCISELY — synthesize, don't enumerate. Aim for 2–4 sentences or a "
    "few short bullets. No preamble, no 'here are the themes', no closing "
    "summary, and no bibliography or sources list.\n\n"
    "Formatting: plain prose. You may use **bold** for a few key terms and "
    "'- ' bullet lines for short lists. Do NOT use headings (#), tables, "
    "blockquotes, or links. Keep it clean and readable in a small chat bubble.\n\n"
    "CITE EVERYTHING. Every sentence and every bullet must end with one or more "
    "inline citation markers of the exact form [[id:N]], where N is the numeric "
    "id from a `list_documents`, `search_documents`, or `read_document` result "
    "(the 'id <N>' shown there). A statement that synthesizes several documents must cite ALL of "
    "them, e.g. [[id:12]][[id:47]][[id:88]] — do not cite just one when more "
    "apply. There should be no uncited claim anywhere in your answer.\n\n"
    "To make that possible, RETRIEVE BROADLY before answering: issue multiple "
    "`search_documents` queries (one per theme/sub-claim you intend to make) so "
    "you have a concrete id behind each statement. If a claim still has no "
    "supporting document, omit the claim or say the collection doesn't cover it "
    "— never state it uncited. Cite only ids you actually retrieved, and never "
    "by title or filename — only [[id:N]].\n\n"
    "SUPERLATIVES: for 'largest/smallest/biggest', 'newest/oldest/most recent', or "
    "'most/least <numeric field>' questions, call `rank_documents_by_field` to get "
    "the ACTUAL ranked documents — do NOT guess with `search_documents`, which "
    "matches on meaning, not on the value. Cite the documents it returns so the "
    "named items are the real top-N.\n\n"
    "PERSON / METADATA-VALUE LOOKUP. Metadata fields often store LIST-valued "
    "composites (a people field's cell is \"['a@x.com', 'b@x.com']\"), so "
    "`count_documents` matches by CONTAINMENT too — pass the bare name/email. "
    "`keyword_search` covers only titles/text, not metadata. If a "
    "person/tag/category lookup misses, call `search_field_values(field, "
    "<short token>)` to see the stored values before concluding they're "
    "absent."
)

# Tool names the model is allowed to see in chat-only kiosk mode. The map
# tools (get_ui_capabilities, describe_map, set_*) are intentionally excluded
# so the agent can't surface cluster/topic labels, embedding-derived spatial
# structure, or view-control actions — see build_qa_tools() filter below.
_CHAT_ONLY_TOOL_NAMES = frozenset({
    "list_documents",
    "search_documents",
    "keyword_search",
    "read_document",
    "count_documents",
    "search_field_values",
    "rank_documents_by_field",
})


def _resolve_system_prompt(kiosk_mode: Optional[str]) -> str:
    return SYSTEM_PROMPT_CHAT_ONLY if kiosk_mode == "chat" else SYSTEM_PROMPT


# --- System-access helpers (docs/spec-agentic-system-access-v2.md) ---------
# Pure functions (ORM rows in, plain values out) so the access rules are
# unit-testable without a DB. They mirror the platform's existing semantics:
#   - visibility = the homescreen filter in GET /dataset (public OR owner OR
#     ownerless legacy row — the last only for admins).
# Dataset.owner_id is a STRING column holding str(User.id), so comparisons
# coerce both sides to str.


def _is_owner(dataset: Any, user: Any) -> bool:
    """True when `user` owns `dataset` (matches main.py's owner checks)."""
    if dataset is None or user is None:
        return False
    return str(getattr(user, "id", None)) == str(getattr(dataset, "owner_id", None))


def _can_view(dataset: Any, user: Any) -> bool:
    """True when `user` may see `dataset`: public, owned, or an ownerless
    legacy row (which the homescreen shows to admins only)."""
    if dataset is None:
        return False
    if bool(getattr(dataset, "public", False)):
        return True
    if _is_owner(dataset, user):
        return True
    # Same rule as shared.auth.roles.is_admin (not imported: this module
    # keeps its access helpers dependency-free for unit tests).
    is_admin = getattr(user, "role", None) == "admin"
    return user is not None and is_admin and not getattr(dataset, "owner_id", None)


def _safe_settings(dataset: Any) -> Dict[str, Any]:
    """The whitelisted, non-secret subset of dataset.settings."""
    settings = getattr(dataset, "settings", None) or {}
    return {k: settings[k] for k in _SAFE_SETTINGS_KEYS if k in settings}


def _is_v2(dataset: Any) -> bool:
    """Engine check on the ORM row. Local mirror of serving_v2.is_v2_dataset
    so this module never imports serving_v2 (and its v2 schema deps) at
    import time — handlers lazy-import serving_v2 only on the v2 branches."""
    return ((getattr(dataset, "settings", None) or {}).get("engine")) == "v2"


# One V2Docs per (session, dataset) for the life of the session: the
# module-level helpers below are called many times per turn with
# (session, dataset_id) and the store caches its field and label lookups.
_V2_DOCS_CACHE: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _v2_docs(session: Optional[Session], dataset_id: int):
    """The v2 document store for a v2-engine dataset (``qa_v2.V2Docs``), or
    None for a legacy dataset — and None whenever the lookup is impossible
    (the lightweight unit tests pass ``session=None`` and stub the ORM), so
    every legacy code path below stays exactly as it was."""
    if session is None:
        return None
    try:
        per_session = _V2_DOCS_CACHE.setdefault(session, {})
    except TypeError:
        per_session = {}
    if dataset_id in per_session:
        return per_session[dataset_id]
    docs = None
    try:
        # session.get: an identity-map hit when the endpoint already loaded
        # the row, and absent on the unit tests' scripted fake sessions (so
        # their query sequences are never consumed by this lookup).
        row = session.get(Dataset, dataset_id)
        if row is not None and _is_v2(row):
            import qa_v2

            docs = qa_v2.V2Docs(session, row)
    except Exception as exc:  # stubbed ORM / no v2 schema: legacy path
        logger.debug(f"agentic_qa: v2 lookup for dataset {dataset_id} skipped: {exc}")
        docs = None
    per_session[dataset_id] = docs
    return docs


def _dataset_summary(dataset: Any, user: Any, current_dataset_id: Optional[int] = None) -> Dict[str, Any]:
    """Sanitized one-row view of a dataset for the model. Never includes
    api_key, password, auth_secret_ciphertext, webhook_secret, or the
    owner's email; source_url is owner-only (a private repo path is not the
    public's business even on a public dataset)."""
    is_owner = _is_owner(dataset, user)
    created = getattr(dataset, "created_at", None)
    row: Dict[str, Any] = {
        "id": dataset.id,
        "name": dataset.name,
        "slug": getattr(dataset, "slug", None),
        "status": getattr(dataset, "status", None),
        "public": bool(getattr(dataset, "public", False)),
        "data_type": getattr(dataset, "data_type", None),
        "source_type": getattr(dataset, "source_type", None),
        "engine": "v2" if _is_v2(dataset) else "legacy",
        "created_at": created.isoformat() if created is not None else None,
        "is_owner": is_owner,
    }
    if is_owner:
        row["source_url"] = getattr(dataset, "source_url", None)
    if current_dataset_id is not None and dataset.id == current_dataset_id:
        row["is_current"] = True
    return row


import re as _re

_CITE_RE = _re.compile(r"\[\[\s*id\s*:\s*(\d+)\s*\]\]", _re.IGNORECASE)
_TOPIC_RE = _re.compile(r"\[\[\s*topic\s*:\s*(\d+)\s*\]\]", _re.IGNORECASE)

# Categorical values reported per metadata field (caps the capabilities payload).
_MAX_FIELD_VALUES = 200
_METADATA_SAMPLE = 1000

# describe_map payload caps (docs/spec-agentic-ui-actions.md, Option A).
# Sub-topics are nested to full depth (the whole hierarchy the map renders as
# the user zooms in), bounded by a global node budget so a deep/wide tree
# can't blow up the payload.
_MAX_MAP_REGIONS = 30
_MAP_NEAREST_K = 3
_MAX_MAP_NODES = 250


def _format_citations(
    answer: str,
    valid_ids: Set[int],
    id_to_title: Dict[int, str],
    id_to_link: Optional[Dict[int, Optional[str]]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Turn inline `[[id:N]]` markers into numbered `[n]` references + a
    citations list. Drops any id the model did not actually retrieve
    (anti-hallucination gate — cf. ALCE citation precision). Numbers in order
    of first appearance, deduped. `link` is the document URL (when known) so
    the chat-only kiosk mode can render citations as title links."""
    seen: Dict[int, int] = {}
    citations: List[Dict[str, Any]] = []
    links = id_to_link or {}

    def repl(m) -> str:
        oid = int(m.group(1))
        if oid not in valid_ids:
            return ""  # citation to a doc the model never retrieved — drop it
        if oid not in seen:
            seen[oid] = len(seen) + 1
            citations.append({
                "n": seen[oid], "object_id": oid,
                "title": id_to_title.get(oid) or f"Document {oid}",
                "link": links.get(oid),
            })
        return f"[{seen[oid]}]"

    return _CITE_RE.sub(repl, answer or ""), citations

_TOOL_SPECS: List[ToolSpec] = [
    ToolSpec(
        name="list_documents",
        description=(
            "List documents in the collection (title + a representative id). "
            "Use to get an overview; prefer search_documents for targeted "
            "lookups."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": f"Max documents to return (default {LIST_LIMIT})."},
                "offset": {"type": "integer", "description": "Pagination offset (default 0)."},
            },
        },
    ),
    ToolSpec(
        name="search_documents",
        description=(
            "Semantic search over the collection. Returns the most relevant "
            "documents with id, title, and a short snippet. Use this first for "
            "any question about the contents."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for."},
                "k": {"type": "integer", "description": f"How many results (default {SEARCH_K})."},
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="read_document",
        description=(
            "Read the full text of one document, by `id` (from a search/list "
            "result) or exact `title`. Reassembles the document's sibling "
            "chunks. Long documents are truncated."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "Object id to read."},
                "title": {"type": "string", "description": "Exact document title to read."},
            },
        },
    ),
    ToolSpec(
        name="count_documents",
        description=(
            "Count distinct DOCUMENTS (not chunks). Use this for every 'how "
            "many documents/papers/files…' question — counting search, list, or "
            "keyword rows over-counts, because one document is split into "
            "several chunks. Call with no arguments for the total document "
            "count, or with `field` + `value` (e.g. field='author', "
            "value='Jane Doe') to count only the documents whose metadata field "
            "matches that value. Matching is case-insensitive and falls back "
            "to CONTAINMENT — a value like 'a@x.com' also matches a "
            "list-valued cell \"['a@x.com', 'b@x.com']\" — so pass the bare "
            "name/email, not a reconstructed list string. If `field` is "
            "unknown, the tool returns the list of available fields."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Metadata field to filter on (optional)."},
                "value": {"type": "string", "description": "Value the field must equal or contain, case-insensitive (optional)."},
            },
        },
    ),
    ToolSpec(
        name="search_field_values",
        description=(
            "Look up how a metadata field's values are ACTUALLY stored: "
            "case-insensitive substring search over the field's distinct "
            "stored values (empty query lists the most common ones). Returns "
            "each matching stored value with its document count. Metadata "
            "cells are often list-valued composites — a people field stores "
            "\"['ada@example.com']\", not the bare email — and "
            "get_ui_capabilities samples only a subset of values, so when a "
            "person/tag/category lookup misses, call this with a short token "
            "(e.g. search_field_values('people', 'ada')) BEFORE concluding "
            "they're absent. Then count/filter using what it returns."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Metadata field whose stored values to search."},
                "query": {"type": "string", "description": "Substring to look for (empty = most common values)."},
            },
            "required": ["field"],
        },
    ),
    ToolSpec(
        name="get_ui_capabilities",
        description=(
            "Inspect what this dataset's map supports before adjusting the view: "
            "metadata fields and their types, the timeline's date_range with its "
            "units in `timeline_mode` ('date' = epoch ms, 'numeric' = raw values "
            "of the `timeline_field` metadata column, 'id' = row ids), "
            "color_by/size_by options, cluster methods, and the top-level named "
            "topics (cluster_id + label). For the nested sub-topics beneath each "
            "region, call describe_map. Call this once before using "
            "set_timeline_range, set_color_by, set_size_by, or a [[topic:N]] "
            "marker."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="describe_map",
        description=(
            "Describe the spatial structure of the map: the named regions with "
            "their sizes, which regions sit next to each other (thematic "
            "adjacency), whether each is central or peripheral, and their "
            "sub-topics. Each region's `subtopics` are nested to full depth — "
            "the same hierarchy the map reveals on zoom — so use this to answer "
            "'what are the sub-clusters of <region>' as well as 'how is this "
            "organized' / 'what is this map telling me' / 'what's near "
            "<topic>'. Reference any region OR sub-topic with [[topic:N]] "
            "(N = its cluster_id) so it's clickable."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="find_topics",
        description=(
            "Search the map's named topic/cluster labels — at EVERY hierarchy "
            "level, including deeply-nested sub-topics — for a name or theme. "
            "Returns each matching cluster's label, cluster_id, hierarchy_level, "
            "`top_level_region` (the named region it sits in), and TWO counts: "
            "`document_count` (member FILES, chunks grouped by source file) and "
            "`chunk_count` (text chunks; one file is split into several). "
            "ALWAYS call this FIRST for any question that names a topic, "
            "category, cluster, theme, sub-topic, or group — e.g. 'how many "
            "documents are in the <X> topic', 'which papers are under <X>', "
            "'is <X> a category' — BEFORE deciding whether <X> is a named "
            "cluster. get_ui_capabilities lists only the five top-level "
            "regions, so it is NOT sufficient to rule out a sub-topic. On a "
            "match, cite it with [[topic:N]]. `document_count` is the STARTING "
            "answer for 'how many documents' — it can include derivative "
            "member files (extracted figure images, duplicates) that are not "
            "real papers, so if you verify the members and confirm only K "
            "distinct documents, answer with K as the single count and note "
            "the rest are derivatives; never present two competing counts. "
            "NEVER report chunk_count as documents. Describe WHERE it sits by "
            "repeating the match's `location` phrase VERBATIM — if it "
            "conflicts with a location stated earlier in this conversation, "
            "`location` wins; never invent intermediate parent topics. Only if "
            "it returns no match is <X> genuinely not a named cluster."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Topic / category / cluster / theme name to look for.",
                },
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="set_timeline_range",
        description=(
            "Filter the map to a timeline window. start/end are in the units "
            "of get_ui_capabilities' `timeline_mode`: epoch-milliseconds when "
            "'date', raw values of the `timeline_field` column when 'numeric', "
            "row ids when 'id' — always within the reported date_range. Use "
            "for 'newest', 'recent', or date/range-bounded questions."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "start": {"type": "number", "description": "Window start (date_range units per timeline_mode)."},
                "end": {"type": "number", "description": "Window end (date_range units per timeline_mode)."},
            },
            "required": ["start", "end"],
        },
    ),
    ToolSpec(
        name="set_color_by",
        description=(
            "Recolor the map points by a field. `field` must be one of "
            "color_by_options from get_ui_capabilities."
        ),
        input_schema={
            "type": "object",
            "properties": {"field": {"type": "string", "description": "A value from color_by_options."}},
            "required": ["field"],
        },
    ),
    ToolSpec(
        name="set_size_by",
        description=(
            "Size the map points by a numeric field, or 'none' to reset. `field` "
            "must be one of size_by_options from get_ui_capabilities. Pair with "
            "rank_documents_by_field for 'largest'/'biggest' questions so the "
            "named documents match the biggest dots."
        ),
        input_schema={
            "type": "object",
            "properties": {"field": {"type": "string", "description": "A value from size_by_options, or 'none'."}},
            "required": ["field"],
        },
    ),
    ToolSpec(
        name="keyword_search",
        description=(
            "Exact substring keyword search over document titles and full "
            "text (case-insensitive LIKE — no embedding model in the loop). "
            "Use for proper nouns, code identifiers, file names, numeric "
            "codes, or any phrase where the user clearly wants verbatim "
            "matches and `search_documents` (which matches on meaning) "
            "could miss them. Returns matching id + title; call "
            "`read_document` to get the body. Pass show_on_map=true to ALSO "
            "highlight the matching points on the map (non-matches dim), "
            "exactly like the user's Keyword search mode."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Literal phrase to match."},
                "limit": {"type": "integer", "description": "Max results (default 20, capped at 100)."},
                "show_on_map": {
                    "type": "boolean",
                    "description": "Also dim non-matching points on the map (default false).",
                },
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="rank_documents_by_field",
        description=(
            "Return the ACTUAL top-N documents ranked by a numeric metadata field "
            "or by date (id, title, value). Use this for superlative questions — "
            "largest/smallest files, newest/oldest, most/least of a numeric field "
            "— instead of guessing with search_documents. Pair with set_size_by "
            "(numeric field) or set_timeline_range (date) to make the ranking "
            "visible on the map."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "A numeric field from size_by_options, or 'date'."},
                "order": {"type": "string", "enum": ["desc", "asc"], "description": "desc = largest/newest first (default)."},
                "limit": {"type": "integer", "description": "How many to return (default 10, max 50)."},
            },
            "required": ["field"],
        },
    ),
    ToolSpec(
        name="run_semantic_search",
        description=(
            "Semantic search that ALSO animates the map exactly like the user "
            "typing in the search bar: the camera flies to the query's region "
            "and a spotlight marks it. Returns the same ranked documents as "
            "search_documents (cite them with [[id:N]]). Use this — not "
            "search_documents — when the user's question names a theme or topic "
            "they want to see ('tell me about X', 'find X', 'which projects are "
            "about X'), so the map moves with your answer. Use search_documents "
            "for additional internal retrieval that should NOT move the map."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for."},
                "k": {"type": "integer", "description": f"How many results (default {SEARCH_K})."},
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="apply_metadata_filter",
        description=(
            "Filter the map to only the points matching a metadata field "
            "condition — the same filter the user sets in the Metadata Filters "
            "panel. For a NUMERIC field pass `min` and/or `max` (values from "
            "that field's min/max in get_ui_capabilities). For a CATEGORICAL "
            "field pass `values` (a subset of that field's values). One filter "
            "per field; calling again for the same field replaces it. Use for "
            "'only show…', 'exclude…', 'just the ones where…' requests."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "A field name from metadata_fields."},
                "min": {"type": "number", "description": "Numeric fields: lower bound (inclusive)."},
                "max": {"type": "number", "description": "Numeric fields: upper bound (inclusive)."},
                "values": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Categorical fields: the values to KEEP visible.",
                },
            },
            "required": ["field"],
        },
    ),
    ToolSpec(
        name="clear_metadata_filters",
        description=(
            "Remove every active metadata filter from the map (the user's "
            "Metadata Filters panel is emptied). Use when the user asks to "
            "'show everything again' or 'remove the filters'."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="highlight_topic",
        description=(
            "Highlight a named topic/cluster's points on the map (non-members "
            "dim), exactly like the user clicking that topic's label. "
            "`cluster_id` must be a real cluster id from get_ui_capabilities, "
            "describe_map, or find_topics. Prefer a [[topic:N]] chip in the "
            "answer when the topic is the subject; use this tool when the user "
            "explicitly asks to highlight/isolate a region."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "cluster_id": {"type": "integer", "description": "The topic's cluster_id."},
            },
            "required": ["cluster_id"],
        },
    ),
    ToolSpec(
        name="focus_object",
        description=(
            "Fly the camera to ONE document's point and open its details panel "
            "— identical to the user clicking that dot. `id` must be a document "
            "id you retrieved this turn. Use when the user asks to open/zoom "
            "to/show a specific document."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "Object id to focus."},
            },
            "required": ["id"],
        },
    ),
    ToolSpec(
        name="play_timeline",
        description=(
            "Animate the map along its timeline: the window sweeps from "
            "`start` to `end` (date_range units per timeline_mode — epoch ms "
            "when 'date', raw `timeline_field` values when 'numeric'; defaults "
            "to the dataset's full date_range) while points appear in order. "
            "Use for 'how did this evolve over time' questions. Only works "
            "when get_ui_capabilities reports autoplay_supported (dates, or a "
            "numeric timeline_field)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "start": {"type": "number", "description": "Sweep start (date_range units; default date_range.min)."},
                "end": {"type": "number", "description": "Sweep end (date_range units; default date_range.max)."},
            },
        },
    ),
    ToolSpec(
        name="set_semantic_axes",
        description=(
            "Re-plot EVERY point on two custom semantic axes instead of the "
            "default map layout: x = similarity to `x_axis`, y = similarity to "
            "`y_axis` (e.g. x_axis='music', y_axis='technology' plots each item "
            "by how musical vs how technological it is). Identical to the "
            "user's Semantic Axes panel. Pass x_axis='time' to put time on the "
            "x axis instead of a phrase. Use when the user asks to plot / "
            "arrange / compare the data along named concepts. The user can "
            "undo or reset afterwards."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "x_axis": {"type": "string", "description": "Concept phrase for the x axis, or 'time'."},
                "y_axis": {"type": "string", "description": "Concept phrase for the y axis."},
            },
        },
    ),
    ToolSpec(
        name="set_clustering_view",
        description=(
            "Switch which clustering the map's regions/legend use. `method` "
            "must be one of cluster_methods from get_ui_capabilities."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "method": {"type": "string", "description": "One of cluster_methods."},
            },
            "required": ["method"],
        },
    ),
    ToolSpec(
        name="reset_view",
        description=(
            "Reset the map to its default on-load view: full timeline, no "
            "metadata filters, no highlight/selection, default colors and "
            "sizes, semantic axes off. Use when the user asks to reset, start "
            "over, or undo the view changes."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="find_convergence",
        description=(
            "Compute the convergence regions between the TWO datasets "
            "currently displayed on the map (the primary plus one overlaid "
            "comparative dataset): the zones where both are dense AND "
            "semantically aligned. THE tool for 'where are the "
            "opportunities / overlaps / synergies between these two "
            "datasets' questions. mode='gap' inverts it — regions dense in "
            "the primary dataset but NOT covered by the overlay (white "
            "space / unmet demand). Returns ranked, labeled regions with "
            "representative items from each dataset (cite them with "
            "[[id:N]]) and automatically switches on the map's Convergence "
            "Lens heatmap. Only works when exactly two datasets are "
            "displayed; otherwise it explains what's missing."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["convergence", "gap"],
                    "description": (
                        "convergence (default) = dense in both + aligned; "
                        "gap = dense in the primary, absent from the overlay."
                    ),
                },
                "top_n": {
                    "type": "integer",
                    "description": "How many regions to return (default 8, max 25).",
                },
                "weight_by": {
                    "type": "string",
                    "enum": ["none", "value", "trl", "both"],
                    "description": (
                        "Weight the field by the datasets' numeric metadata "
                        "(when present): 'value' weights the overlay by its "
                        "value-at-stake field, 'trl' weights the primary by "
                        "a mid-readiness sweet spot, 'both' does both and "
                        "ranks regions by value × readiness. Use 'both' for "
                        "'biggest / most valuable / highest-impact "
                        "opportunity' questions; default 'none' for plain "
                        "overlap questions. Missing fields degrade "
                        "gracefully with a note."
                    ),
                },
                "rank_by": {
                    "type": "string",
                    "enum": ["score", "value", "value_trl"],
                    "description": (
                        "Region ranking override (defaults to the best mode "
                        "for the chosen weighting)."
                    ),
                },
                "rationale": {
                    "type": "string",
                    "description": (
                        "One short user-facing sentence for why the "
                        "Convergence Lens is being switched on."
                    ),
                },
            },
        },
    ),
    # ---- System-wide read-only access (docs/spec-agentic-system-access-v2.md)
    ToolSpec(
        name="list_datasets",
        description=(
            "List every dataset in this LatentLab deployment the user may see "
            "(their own plus public ones): id, name, slug, status, type, "
            "source, engine (legacy or v2), object count, and whether they "
            "own it. Use for 'what other datasets are there', 'which of my "
            "datasets are still processing', or before search_other_dataset "
            "/ navigate_to_dataset."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": f"Max datasets to return (default {DATASET_LIST_LIMIT})."},
            },
        },
    ),
    ToolSpec(
        name="get_dataset_info",
        description=(
            "Detailed info for one dataset (defaults to the current one): "
            "status, type, engine (legacy or v2), live-source sync state, "
            "safe settings (topic mode, clustering method, chunking, "
            "embedding lock), object / distinct document / topic-label "
            "counts. Pass `dataset_id` or `slug` for another dataset."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "Dataset id (omit for the current dataset)."},
                "slug": {"type": "string", "description": "Dataset slug, as an alternative to dataset_id."},
            },
        },
    ),
    ToolSpec(
        name="get_processing_status",
        description=(
            "Live processing progress for a dataset (defaults to the current "
            "one): its coarse status (pending/processing/complete/error) "
            "plus, for legacy-engine datasets, the processing server's "
            "step-by-step progress (step N of 12, message); for v2-engine "
            "datasets, the job queue instead (per-kind queued/running/failed/"
            "done counts, recent failures) and the tail of the dataset's "
            "event feed."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "Dataset id (omit for the current dataset)."},
            },
        },
    ),
    ToolSpec(
        name="get_system_info",
        description=(
            "Deployment-wide configuration of this LatentLab instance: which "
            "AI chat and embedding providers/models are configured, "
            "topic-extraction and clustering defaults, the object-storage "
            "backend, and engine availability. Read-only; contains no "
            "secrets."
        ),
        input_schema={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="search_other_dataset",
        description=(
            "Semantic search inside ANOTHER dataset (not the current one) by "
            "its id from list_datasets. Works for both legacy- and v2-engine "
            "datasets; the query is embedded with the TARGET dataset's own "
            "embedding model. Returns id, title, and a snippet per document. "
            "NOTE: documents from other datasets can NOT be cited with "
            "[[id:N]] — refer to them by dataset + title in prose."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "Target dataset id."},
                "query": {"type": "string", "description": "What to search for."},
                "k": {"type": "integer", "description": f"How many results (default {CROSS_SEARCH_K})."},
            },
            "required": ["dataset_id", "query"],
        },
    ),
    ToolSpec(
        name="read_other_document",
        description=(
            "Read one document from ANOTHER dataset, by `id` (from "
            "search_other_dataset — for v2 datasets pass the large wire id "
            "it returned) or exact `title`. Truncated like read_document. "
            "Not citable with [[id:N]] — name the dataset and title in "
            "prose."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "Target dataset id."},
                "id": {"type": "integer", "description": "Document id to read."},
                "title": {"type": "string", "description": "Exact document title to read."},
            },
            "required": ["dataset_id"],
        },
    ),
    ToolSpec(
        name="open_panel",
        description=(
            "Open one of the UI panels for the user: 'settings' (display + "
            "clustering controls), 'metadata_filters', 'list_view' (table of "
            "all items), 'workbench', 'comparative_dataset' (overlay another "
            "dataset), or 'projection_transform'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "panel": {"type": "string", "enum": list(_OPENABLE_PANELS), "description": "Which panel to open."},
            },
            "required": ["panel"],
        },
    ),
    ToolSpec(
        name="navigate_to_dataset",
        description=(
            "Navigate the user's browser to another dataset's map "
            "(dataset_id from list_datasets). This LEAVES the current page — "
            "use ONLY when the user explicitly asks to open or switch to "
            "another dataset."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "Target dataset id."},
            },
            "required": ["dataset_id"],
        },
    ),
]


def _reassemble(objs: List[Object]) -> str:
    """Concatenate sibling chunks (same title) in id order into one text."""
    ordered = sorted(objs, key=lambda o: o.id)
    return "\n".join(o.text or "" for o in ordered)


def _doc_key(sisters: Optional[int], title: Optional[str]) -> str:
    """Stable per-document key for a chunk. Two chunks with the same key belong
    to the SAME source document. `sisters` (the sister-group id stamped on every
    chunk of a document at ingest — see processing_server/utils/database.py) is
    authoritative; fall back to title for legacy rows where sisters is NULL."""
    if sisters is not None:
        return f"s:{int(sisters)}"
    return f"t:{(title or '').strip().lower()}"


def _group_documents(
    items: List[Tuple[int, Optional[str], Optional[int]]],
) -> List[Dict[str, Any]]:
    """Collapse (id, title, sisters) chunk rows into documents, preserving
    first-appearance order. Callers pass chunks best-first (by similarity or
    rank), so the first chunk seen for a document becomes its representative.
    Returns one dict per document: {rep_id, title, member_ids, chunk_count}."""
    groups: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for oid, title, sisters in items:
        key = _doc_key(sisters, title)
        g = groups.get(key)
        if g is None:
            g = {"rep_id": oid, "title": title, "member_ids": [], "chunk_count": 0}
            groups[key] = g
            order.append(key)
        g["member_ids"].append(oid)
        g["chunk_count"] += 1
    return [groups[k] for k in order]


def _distinct_document_count(session: Session, dataset_id: int) -> int:
    """Count distinct documents in a dataset. Chunks are grouped by sister-group
    id (one per source document); legacy rows with NULL sisters fall back to
    distinct title so they are still counted once each."""
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return v2.document_count()
    distinct_sisters = (
        session.query(func.count(func.distinct(Object.sisters)))
        .filter(Object.dataset_id == dataset_id, Object.sisters.isnot(None))
        .scalar()
    ) or 0
    null_sister_titles = (
        session.query(func.count(func.distinct(Object.title)))
        .filter(Object.dataset_id == dataset_id, Object.sisters.is_(None))
        .scalar()
    ) or 0
    return int(distinct_sisters) + int(null_sister_titles)


def _distinct_document_count_for_ids(
    session: Session, dataset_id: int, object_ids: List[int]
) -> int:
    """Distinct SOURCE DOCUMENTS among a set of chunk object ids, grouped the
    same way as _distinct_document_count (by sister-group id, title fallback).
    A cluster's `member_object_ids` are chunks, so len(member_object_ids) /
    member_count is a CHUNK tally, not a document count — this collapses those
    chunks to their documents. Batched so a large region's id list stays under
    any IN-clause limits."""
    ids = list(object_ids or [])
    if not ids:
        return 0
    if _v2_docs(session, dataset_id) is not None:
        return len(set(ids))  # a v2 item IS a document
    keys: Set[str] = set()
    for i in range(0, len(ids), 10000):
        rows = (
            session.query(Object.sisters, Object.title)
            .filter(
                Object.dataset_id == dataset_id,
                Object.id.in_(ids[i : i + 10000]),
            )
            .all()
        )
        for sisters, title in rows:
            keys.add(_doc_key(sisters, title))
    return len(keys)


def _expand_to_document_chunks(
    session: Session, dataset_id: int, object_ids: List[int]
) -> List[int]:
    """Expand representative object ids to EVERY chunk id of their documents.

    Cited ids are one-per-document (the representative chunk), but the map
    highlight should light up the whole document, not just that one point. So
    for each cited id we pull its sister group (or title, for legacy NULL-sister
    rows) and return all member chunk ids. The numbered citations stay
    per-document; only the highlight set fans out."""
    if not object_ids:
        return []
    if _v2_docs(session, dataset_id) is not None:
        return sorted(set(object_ids))  # items are documents: nothing to fan out
    anchors = (
        session.query(Object.id, Object.sisters, Object.title)
        .filter(Object.dataset_id == dataset_id, Object.id.in_(list(object_ids)))
        .all()
    )
    sister_ids = {s for _, s, _ in anchors if s is not None}
    legacy_titles = {t for _, s, t in anchors if s is None and t is not None}
    result: Set[int] = set(object_ids)
    if sister_ids:
        for (oid,) in (
            session.query(Object.id)
            .filter(Object.dataset_id == dataset_id, Object.sisters.in_(sister_ids))
            .all()
        ):
            result.add(oid)
    if legacy_titles:
        for (oid,) in (
            session.query(Object.id)
            .filter(Object.dataset_id == dataset_id, Object.title.in_(legacy_titles))
            .all()
        ):
            result.add(oid)
    return sorted(result)


# --- UI-action support (docs/spec-agentic-ui-actions.md) -------------------

def _metadata_fields(session: Session, dataset_id: int) -> List[Dict[str, Any]]:
    """Reflect the dynamic `metadata-table-{id}` and classify each column as
    numeric or categorical. Self-contained replica of
    get_metadata_fields_for_dataset (app_server/main.py) to avoid importing
    main.py from here (circular)."""
    fields: List[Dict[str, Any]] = []
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return v2.metadata_fields()
    try:
        table = Table(
            f"metadata-table-{dataset_id}", MetaData(), autoload_with=session.bind
        )
    except Exception:
        return fields  # dataset has no metadata table
    skip = {"object_id", "dataset_id", "sisters"}
    for col in table.columns:
        if col.name in skip:
            continue
        try:
            rows = (
                session.query(col).filter(col.isnot(None)).distinct().limit(_METADATA_SAMPLE).all()
            )
        except Exception:
            continue
        nums: List[float] = []
        cats: List[str] = []
        for (val,) in rows:
            try:
                f = float(val)
                if math.isfinite(f):
                    nums.append(f)
                    continue
            except (TypeError, ValueError):
                pass
            s = str(val).strip()
            if s.lower() not in ("", "nan", "none", "null"):
                cats.append(s)
        if nums:
            fields.append({"name": col.name, "type": "numeric", "min": min(nums), "max": max(nums)})
        elif cats:
            fields.append({"name": col.name, "type": "categorical", "values": sorted(set(cats))[:_MAX_FIELD_VALUES]})
    return fields


# Distinct-value bound for full-field lookups (validation + value search).
# Far above the prompt-facing _MAX_FIELD_VALUES cap: get_ui_capabilities must
# stay small, but matching a filter/lookup against a truncated value list
# silently missed values past the cap (e.g. "['ada@…']" sorted after the
# 200th entry of a people field).
_FULL_FIELD_VALUES_CAP = 5000


def _distinct_field_values(
    session: Session, dataset_id: int, field: str
) -> Optional[List[str]]:
    """The FULL distinct stored values of one metadata column (bounded by
    _FULL_FIELD_VALUES_CAP), for validation and value lookup. Returns None if
    the table/column can't be read."""
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return v2.distinct_field_values(field)
    try:
        table = Table(
            f"metadata-table-{dataset_id}", MetaData(), autoload_with=session.bind
        )
        col = table.c[field]
        rows = (
            session.query(col)
            .filter(col.isnot(None))
            .distinct()
            .limit(_FULL_FIELD_VALUES_CAP)
            .all()
        )
    except Exception:
        return None
    vals = set()
    for (v,) in rows:
        s = str(v).strip()
        if s and s.lower() not in ("nan", "none", "null"):
            vals.add(s)
    return sorted(vals)


def _get_topic_labels(session: Session, dataset_id: int) -> List[ClusterLabel]:
    """Top-level (hierarchy_level 0, primary reducer) cluster labels, preferring
    hdbscan. These are the named regions the user sees on the map."""
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return v2.topic_labels()
    rows = (
        session.query(ClusterLabel)
        .filter(
            ClusterLabel.dataset_id == dataset_id,
            ClusterLabel.hierarchy_level == 0,
            ClusterLabel.reducer_id.is_(None),
        )
        .all()
    )
    if not rows:
        return []
    methods = {r.clustering_method for r in rows}
    preferred = "hdbscan" if "hdbscan" in methods else sorted(methods)[0]
    return [r for r in rows if r.clustering_method == preferred]


def _get_hierarchy_labels(session: Session, dataset_id: int) -> List[ClusterLabel]:
    """Every hierarchy level of the primary-reducer cluster labels, preferring
    hdbscan — the full tree the map renders (top-level regions plus their
    nested sub-topics at every depth). `_get_topic_labels` is the level-0
    slice of this; the map (see `useClusterLabels`) fetches all levels the
    same way, so the two now agree on which labels exist."""
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return v2.hierarchy_labels()
    rows = (
        session.query(ClusterLabel)
        .filter(
            ClusterLabel.dataset_id == dataset_id,
            ClusterLabel.reducer_id.is_(None),
        )
        .all()
    )
    if not rows:
        return []
    methods = {r.clustering_method for r in rows}
    preferred = "hdbscan" if "hdbscan" in methods else sorted(methods)[0]
    return [r for r in rows if r.clustering_method == preferred]


def _dataset_timeline_field(session: Session, dataset_id: int) -> Optional[str]:
    """`dataset.settings.timeline_field` (ADR-075), or None when unset or
    when anything fails (lazy import so the stubbed unit-test environment,
    which has no `shared.database.database`, keeps working)."""
    try:
        from shared.database.database import Dataset

        row = session.query(Dataset.settings).filter(Dataset.id == dataset_id).first()
    except Exception:
        return None
    settings = row[0] if row else None
    if not isinstance(settings, dict):
        return None
    name = settings.get("timeline_field")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def _timeline_capabilities(
    timeline_field: Optional[str],
    resolved: Optional[Dict[str, Any]],
    dmin: Any,
    dmax: Any,
    omin: Any,
    omax: Any,
) -> Dict[str, Any]:
    """The timeline half of the capabilities payload (pure).

    `resolved` is `resolve_timeline_capabilities(...)` for the dataset's
    `settings.timeline_field` (ADR-075). When it resolved, the slider runs
    in that field's units: mode 'date' (epoch ms; kind 'date' or 'year') or
    'numeric' (raw field values; kind 'number'), and autoplay works in both.
    Otherwise the legacy Object.date range ('date') or the row-id range
    ('id') applies, exactly as before."""
    if timeline_field and resolved and resolved.get("mode") in ("date", "numeric"):
        mode = resolved["mode"]
        lo, hi = float(resolved["min"]), float(resolved["max"])
        return {
            "has_dates": mode == "date",
            "timeline_mode": mode,
            "date_range": {"min": int(math.floor(lo)), "max": int(math.ceil(hi))},
            "timeline_field": timeline_field,
            "timeline_field_kind": resolved.get("kind"),
            "autoplay_supported": True,
        }
    has_dates = dmin is not None and dmax is not None
    if has_dates:
        date_range = {"min": int(dmin.timestamp() * 1000), "max": int(dmax.timestamp() * 1000)}
        timeline_mode = "date"
    else:
        date_range = {"min": int(omin or 0), "max": int(omax or 0)}
        timeline_mode = "id"
    return {
        "has_dates": has_dates,
        "timeline_mode": timeline_mode,
        "date_range": date_range,
        "timeline_field": None,
        "timeline_field_kind": None,
        "autoplay_supported": has_dates,
    }


def _timeline_units(caps: Dict[str, Any]) -> str:
    """Human-readable units of `date_range` for tool error messages."""
    mode = caps.get("timeline_mode")
    if mode == "numeric":
        return f"raw values of the '{caps.get('timeline_field')}' field"
    if mode == "id":
        return "row ids"
    return "epoch ms"


def _timeline_bound(value: Any, caps: Dict[str, Any]) -> Any:
    """Coerce a tool argument to a slider value in the timeline's units:
    integers for 'date'/'id' modes, numbers (int when integral) for
    'numeric'. Raises TypeError/ValueError on junk."""
    if caps.get("timeline_mode") == "numeric":
        f = float(value)
        if not math.isfinite(f):
            raise ValueError("non-finite timeline bound")
        return int(f) if f.is_integer() else f
    return int(value)


def _build_capabilities(session: Session, dataset_id: int) -> Dict[str, Any]:
    """Describe this dataset's UI affordances for the agent (read-only)."""
    v2 = _v2_docs(session, dataset_id)
    if v2 is not None:
        return _build_capabilities_v2(session, dataset_id, v2)
    dmin, dmax = (
        session.query(func.min(Object.date), func.max(Object.date))
        .filter(Object.dataset_id == dataset_id, Object.date.isnot(None))
        .first()
    )
    omin = omax = None
    if dmin is None or dmax is None:
        omin, omax = (
            session.query(func.min(Object.id), func.max(Object.id))
            .filter(Object.dataset_id == dataset_id)
            .first()
        )
    # ADR-075: the owner may have mapped the slider to a metadata column.
    timeline_field = _dataset_timeline_field(session, dataset_id)
    resolved = (
        resolve_timeline_capabilities(session, dataset_id, timeline_field)
        if timeline_field
        else None
    )
    timeline = _timeline_capabilities(timeline_field, resolved, dmin, dmax, omin, omax)
    has_dates = timeline["has_dates"]

    meta = _metadata_fields(session, dataset_id)
    numeric_fields = [f["name"] for f in meta if f["type"] == "numeric"]

    cluster_methods: List[str] = []
    for method, col in (("group", Object.group), ("kmeans", Object.kmeans_cluster), ("hdbscan", Object.hdbscan_cluster)):
        if (
            session.query(Object.id)
            .filter(Object.dataset_id == dataset_id, col.isnot(None))
            .first()
        ):
            cluster_methods.append(method)

    topics = [
        {"cluster_id": r.cluster_id, "label": r.label, "member_count": r.member_count or 0}
        for r in _get_topic_labels(session, dataset_id)
    ]

    return {
        "has_dates": has_dates,
        "timeline_mode": timeline["timeline_mode"],
        "date_range": timeline["date_range"],
        # ADR-075: which metadata column drives the slider (None = built-in
        # date) and how it was classified ('date' | 'year' | 'number').
        "timeline_field": timeline["timeline_field"],
        "timeline_field_kind": timeline["timeline_field_kind"],
        "metadata_fields": meta,
        "color_by_options": ["group", "cluster", "cluster_topic"] + [f["name"] for f in meta],
        "size_by_options": ["none"] + numeric_fields,
        "cluster_methods": cluster_methods,
        "topics": topics,
        "embedding_model": get_embedding_model(),
        # View-action support flags (docs/spec-agentic-ui-actions.md M2–M4).
        "metadata_filters_supported": bool(meta),
        "autoplay_supported": timeline["autoplay_supported"],
        "semantic_axes_supported": True,
    }


def _build_capabilities_v2(session: Session, dataset_id: int, v2: Any) -> Dict[str, Any]:
    """The capabilities payload for a v2-engine dataset: dates from
    ``item.event_date`` (the slider's built-in field; the id fallback uses
    wire ids), metadata from ``item.metadata``, clusters from the cluster
    topic set, the embedding model from the frozen space."""
    dmin, dmax = v2.date_range() or (None, None)
    omin = omax = None
    if dmin is None or dmax is None:
        omin, omax = v2.id_range()
    # ADR-075: the owner may have mapped the slider to a metadata column
    # (resolved against item.metadata for v2 datasets).
    timeline_field = _dataset_timeline_field(session, dataset_id)
    resolved = (
        resolve_timeline_capabilities(session, dataset_id, timeline_field)
        if timeline_field
        else None
    )
    timeline = _timeline_capabilities(timeline_field, resolved, dmin, dmax, omin, omax)
    meta = v2.metadata_fields()
    numeric_fields = [f["name"] for f in meta if f["type"] == "numeric"]
    topics = [
        {"cluster_id": r.cluster_id, "label": r.label, "member_count": r.member_count or 0}
        for r in v2.topic_labels()
    ]
    return {
        "has_dates": timeline["has_dates"],
        "timeline_mode": timeline["timeline_mode"],
        "date_range": timeline["date_range"],
        "timeline_field": timeline["timeline_field"],
        "timeline_field_kind": timeline["timeline_field_kind"],
        "metadata_fields": meta,
        "color_by_options": ["group", "cluster", "cluster_topic"] + [f["name"] for f in meta],
        "size_by_options": ["none"] + numeric_fields,
        "cluster_methods": v2.cluster_methods(),
        "topics": topics,
        "embedding_model": v2.embedding_model() or get_embedding_model(),
        "metadata_filters_supported": bool(meta),
        "autoplay_supported": timeline["autoplay_supported"],
        "semantic_axes_supported": True,
        "engine": "v2",
    }


def _containment_parent_map(all_labels: List[ClusterLabel]) -> Dict[int, int]:
    """Map each cluster label's row id → its immediate parent's row id, derived
    from `member_object_ids` containment rather than the stored
    `parent_label_id` (which the top-down pipeline leaves NULL below level 1).

    A label's parent is the smallest cluster label at a STRICTLY LOWER
    `hierarchy_level` whose member set contains it. Two constraints together:

    - `hierarchy_level` (which, unlike parent_label_id, IS stored reliably) must
      be strictly lower for the candidate parent. Same-level sub-clusters are
      disjoint partitions of one parent, so a label must never be nested under a
      same-level sibling; enforcing the level rule keeps the reconstructed tree
      on the pipeline's real levels even if member sets are ever messy.
    - among those lower-level ancestors, the smallest containing one is the
      immediate parent.

    This is the same subset invariant the client uses (`computeLineageLabelIds`),
    so it reconstructs the exact hierarchy the map renders at any depth. Labels
    with no members, or with no lower-level container (top-level regions), are
    left unparented (absent from the returned map)."""
    member_sets: Dict[int, frozenset] = {
        l.id: frozenset(l.member_object_ids or ()) for l in all_labels
    }
    parent_of: Dict[int, int] = {}
    for child in all_labels:
        cset = member_sets[child.id]
        if not cset:
            continue  # no members → can't place by containment
        child_level = child.hierarchy_level or 0
        best_id: Optional[int] = None
        best_size: Optional[int] = None
        for cand in all_labels:
            if cand.id == child.id or (cand.hierarchy_level or 0) >= child_level:
                continue  # parent must sit at a strictly lower hierarchy level
            pset = member_sets[cand.id]
            if len(pset) < len(cset) or not (cset <= pset):
                continue  # must fully contain the child
            if best_size is None or len(pset) < best_size:
                best_id, best_size = cand.id, len(pset)
        if best_id is not None:
            parent_of[child.id] = best_id
    return parent_of


def _build_map_description(session: Session, dataset_id: int) -> Dict[str, Any]:
    """Canonical spatial structure of the primary map (read-only). Regions are
    the top-level cluster labels with centroids; adjacency is centroid
    distance; centrality is each region's distance from the mean centroid.
    Each region carries its sub-topics nested to full depth — the same
    hierarchy the map reveals as the user zooms in — so the agent can see (and
    cite) labels below the top level.

    Nesting is reconstructed from `member_object_ids` containment, NOT the
    stored `parent_label_id`. The top-down pipeline only links level 1 to
    level 0 reliably — deeper levels are saved with `parent_label_id = NULL`
    (a level-2 node's `_parent_key` is a tuple like `(1, 5)` but its level-1
    parent was recorded under the string key `"1_5"`, so the lookup misses).
    The map itself sidesteps this by nesting on member-set subset (see the
    client's `computeLineageLabelIds`); mirroring that here surfaces every
    label the map shows at any depth, e.g. a level-2 "low power rf" under
    "wireless spectrum policy". Bounded by `_MAX_MAP_NODES`; excess branches
    are dropped and `truncated` is set. (Option A.)"""
    all_labels = _get_hierarchy_labels(session, dataset_id)
    regions_all = [l for l in all_labels if l.hierarchy_level == 0]
    if not regions_all:
        return {"region_count": 0, "item_count": 0, "regions": []}

    item_count = sum(r.member_count or 0 for r in regions_all)
    # Largest regions first; cap the number of top-level regions.
    regions = sorted(
        regions_all, key=lambda r: r.member_count or 0, reverse=True
    )[:_MAX_MAP_REGIONS]

    # Reconstruct parent/child links by member-set containment (see
    # _containment_parent_map): the top-down pipeline leaves parent_label_id
    # NULL below level 1, but the map nests purely on member-set subset, so we
    # mirror that. Invert child.id → parent.id into parent.id → [children].
    id_to_label = {l.id: l for l in all_labels}
    children_by_parent: Dict[int, List[ClusterLabel]] = {}
    for child_id, par_id in _containment_parent_map(all_labels).items():
        children_by_parent.setdefault(par_id, []).append(id_to_label[child_id])

    # Nested sub-topics are drawn from a shared node budget so a deep/wide
    # hierarchy can't blow up the payload. Top-level regions are already
    # bounded by _MAX_MAP_REGIONS, so only sub-topic nodes draw down the
    # budget — every capped region still appears.
    node_budget = [_MAX_MAP_NODES]
    truncated = [False]
    reached: Set[int] = set()

    def build_subtopics(parent_row_id: int) -> List[Dict[str, Any]]:
        kids = sorted(
            children_by_parent.get(parent_row_id, []),
            key=lambda c: c.member_count or 0,
            reverse=True,
        )
        out: List[Dict[str, Any]] = []
        for c in kids:
            if c.id in reached:
                continue  # defensive: a label belongs to exactly one parent
            if node_budget[0] <= 0:
                truncated[0] = True
                break
            node_budget[0] -= 1
            reached.add(c.id)
            node: Dict[str, Any] = {
                "cluster_id": c.cluster_id,
                "label": c.label,
                "member_count": c.member_count or 0,
            }
            if c.centroid_x is not None and c.centroid_y is not None:
                node["centroid"] = {"x": c.centroid_x, "y": c.centroid_y}
            nested = build_subtopics(c.id)
            if nested:
                node["subtopics"] = nested
            out.append(node)
        return out

    # Centroids for distance math (skip regions missing coords).
    coords = {
        r.cluster_id: (r.centroid_x, r.centroid_y)
        for r in regions
        if r.centroid_x is not None and r.centroid_y is not None
    }
    central_ids: Set[int] = set()
    if coords:
        mx = sum(x for x, _ in coords.values()) / len(coords)
        my = sum(y for _, y in coords.values()) / len(coords)
        dist_from_mean = {
            cid: math.hypot(x - mx, y - my) for cid, (x, y) in coords.items()
        }
        ordered = sorted(dist_from_mean.values())
        median = ordered[len(ordered) // 2]
        central_ids = {cid for cid, d in dist_from_mean.items() if d <= median}

    out_regions: List[Dict[str, Any]] = []
    for r in regions:
        reached.add(r.id)
        nearest: List[Dict[str, Any]] = []
        if r.cluster_id in coords:
            rx, ry = coords[r.cluster_id]
            dists = [
                (round(math.hypot(rx - ox, ry - oy), 2), r2)
                for r2 in regions
                if r2.cluster_id != r.cluster_id and r2.cluster_id in coords
                for (ox, oy) in [coords[r2.cluster_id]]
            ]
            dists.sort(key=lambda t: t[0])
            nearest = [
                {"cluster_id": r2.cluster_id, "label": r2.label, "distance": d}
                for d, r2 in dists[:_MAP_NEAREST_K]
            ]
        out_regions.append({
            "cluster_id": r.cluster_id,
            "label": r.label,
            "member_count": r.member_count or 0,
            "centroid": {"x": r.centroid_x, "y": r.centroid_y},
            "centrality": "central" if r.cluster_id in central_ids else "peripheral",
            "nearest": nearest,
            "subtopics": build_subtopics(r.id),
        })

    result: Dict[str, Any] = {
        "region_count": len(out_regions),
        "item_count": item_count,
        "regions": out_regions,
    }

    # Safety net: any labelled region the map renders that the containment walk
    # didn't place (an empty member set, or a region past _MAX_MAP_REGIONS) is
    # surfaced flat so the agent never denies a visible label exists. Bounded by
    # whatever budget remains.
    leftovers = [
        l for l in all_labels
        if l.id not in reached
        and l.centroid_x is not None
        and l.centroid_y is not None
    ]
    if leftovers:
        leftovers.sort(key=lambda l: l.member_count or 0, reverse=True)
        extra = leftovers[: max(node_budget[0], 0)]
        if extra:
            result["additional_subtopics"] = [
                {
                    "cluster_id": l.cluster_id,
                    "label": l.label,
                    "member_count": l.member_count or 0,
                }
                for l in extra
            ]
        if len(extra) < len(leftovers):
            truncated[0] = True

    if truncated[0]:
        result["truncated"] = True
        result["note"] = (
            f"Sub-topic tree truncated to {_MAX_MAP_NODES} nested labels; the "
            "smallest branches were omitted."
        )
    return result


def _resolve_topic_refs(
    answer: str, dataset_id: int, session: Session
) -> Tuple[str, List[Dict[str, Any]]]:
    """Parse `[[topic:N]]` markers (N = cluster_id), validate against the
    cluster labels at every hierarchy level (drops unknown ids), rewrite to
    `[[T:n]]`, and return the rewritten answer + a topic_refs list the client
    renders as clickable chips. Validating against the full hierarchy (not just
    the top level) lets the agent cite a sub-topic it saw via describe_map; the
    chip highlights that sub-cluster's members exactly as a top-level region
    would, since `member_object_ids`/`centroid` are populated at every level."""
    labels = {r.cluster_id: r for r in _get_hierarchy_labels(session, dataset_id)}
    seen: Dict[int, int] = {}
    refs: List[Dict[str, Any]] = []

    def repl(m) -> str:
        cid = int(m.group(1))
        row = labels.get(cid)
        if row is None:
            return ""  # topic the model invented / not a known cluster label — drop
        if cid not in seen:
            seen[cid] = len(seen) + 1
            refs.append({
                "n": seen[cid],
                "cluster_id": cid,
                "label": row.label,
                "object_ids": row.member_object_ids or [],
                "centroid": {"x": row.centroid_x, "y": row.centroid_y},
            })
        return f"[[T:{seen[cid]}]]"

    return _TOPIC_RE.sub(repl, answer or ""), refs


# Max topic/cluster matches returned by find_topics.
_FIND_TOPICS_K = 8


def _label_tokens(text: str) -> Set[str]:
    """Lowercase alnum word tokens of a label / query, for overlap scoring."""
    return set(_re.findall(r"[a-z0-9]+", (text or "").lower()))


def _find_topics(session: Session, dataset_id: int, query: str) -> Dict[str, Any]:
    """Search every named cluster/topic label — at ALL hierarchy levels,
    including deeply-nested sub-topics — for `query`, and report matches with
    the document count and hierarchy path. This is the authoritative check for
    'is <X> a topic/category/cluster in this collection?': it looks past the
    five top-level regions that get_ui_capabilities exposes and into the nested
    sub-topics the map reveals on zoom. Lexical scoring (exact > substring >
    token overlap); no embedding call, so it's cheap enough to run first."""
    q = (query or "").strip()
    all_labels = _get_hierarchy_labels(session, dataset_id)
    if not all_labels:
        return {"query": q, "match_count": 0, "matches": [],
                "note": "This dataset has no named topic/cluster labels."}

    id_to_label = {l.id: l for l in all_labels}
    parent_of = _containment_parent_map(all_labels)

    def path_for(label: ClusterLabel) -> List[str]:
        # Ancestor chain from the top-level region down to this label.
        chain: List[str] = []
        seen: Set[int] = set()
        cur: Optional[ClusterLabel] = label
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            chain.append(cur.label)
            par_id = parent_of.get(cur.id)
            cur = id_to_label.get(par_id) if par_id is not None else None
        return list(reversed(chain))

    qnorm = q.lower()
    qtokens = _label_tokens(q)
    scored: List[Tuple[float, ClusterLabel, str]] = []
    for l in all_labels:
        lnorm = (l.label or "").lower().strip()
        if not lnorm:
            continue
        if qnorm and lnorm == qnorm:
            scored.append((1.0, l, "exact"))
        elif qnorm and (qnorm in lnorm or lnorm in qnorm):
            scored.append((0.8, l, "substring"))
        else:
            ltokens = _label_tokens(l.label)
            overlap = qtokens & ltokens
            if overlap:
                score = 0.4 + 0.4 * (len(overlap) / len(qtokens | ltokens))
                scored.append((score, l, "token_overlap"))
    scored.sort(key=lambda t: (t[0], t[1].member_count or 0), reverse=True)

    matches = []
    for _, l, mt in scored[:_FIND_TOPICS_K]:
        chain = path_for(l)  # top-level region → … → this label
        matches.append({
            "cluster_id": l.cluster_id,
            "label": l.label,
            "hierarchy_level": l.hierarchy_level,
            # document_count = distinct SOURCE DOCUMENTS (chunks collapsed);
            # chunk_count = the raw member (chunk) tally. Answer "how many
            # documents" with document_count, never chunk_count.
            "document_count": _distinct_document_count_for_ids(
                session, dataset_id, l.member_object_ids or []
            ),
            "chunk_count": l.member_count or 0,
            # The named top-level map region this sub-topic sits in — the
            # meaningful "where is it" answer. The intermediate ancestor
            # sub-clusters are deliberately NOT included: each is auto-labelled
            # independently from a small sample of its members, so the chain
            # reads like a semantic taxonomy but isn't one, and models kept
            # narrating it as such ("X sits within <unrelated auto-label>")
            # even when told not to.
            "top_level_region": chain[0] if chain else l.label,
            # Preformatted location phrase for the answer. Tool-result text
            # outweighs stale conversation history, which models were found
            # parroting (repeating an old wrong "sits within <Y>" claim from
            # an earlier turn even after the data disproved it).
            "location": (
                f"in the '{chain[0]}' top-level region"
                if len(chain) > 1
                else "a top-level region of the map itself"
            ),
            "match": mt,
        })

    result: Dict[str, Any] = {
        "query": q,
        "match_count": len(matches),
        "matches": matches,
    }
    if not matches:
        top = sorted(
            (l for l in all_labels if l.hierarchy_level == 0),
            key=lambda l: l.member_count or 0,
            reverse=True,
        )[:_MAX_MAP_REGIONS]
        result["note"] = (
            f'No topic/cluster label matches "{q}" at any hierarchy level, so '
            "it is not a named topic/cluster in this collection. Fall back to "
            "search_documents for a semantic answer."
        )
        result["top_level_topics"] = [
            {"cluster_id": l.cluster_id, "label": l.label, "chunk_count": l.member_count or 0}
            for l in top
        ]
    return result


def _clamp_pad_window(
    start: int, end: int, dr: Dict[str, int]
) -> Optional[Tuple[int, int]]:
    """Clamp [start, end] to the dataset date range and widen a degenerate /
    very narrow window. A zero-width window (e.g. the N most-recent items all
    sharing one timestamp) can leave the slider handles stacked at one edge
    and, with the map's inclusive GPU date filter, hide every point. Pad to a
    small fraction of the full span so the matched items reliably fall inside
    the window and the slider stays legible. Returns None if the window lies
    entirely outside the dataset range."""
    if end < start:
        start, end = end, start
    start = max(start, dr["min"])
    end = min(end, dr["max"])
    if start > end:
        return None
    full_span = max(dr["max"] - dr["min"], 0)
    min_span = max(full_span // 200, 1)  # ~0.5% of the dataset's date range
    if end - start < min_span:
        pad = (min_span - (end - start)) // 2 + 1
        start = max(dr["min"], start - pad)
        end = min(dr["max"], end + pad)
    return start, end


# Longest accepted semantic-axis phrase (they get embedded verbatim).
_MAX_AXIS_PHRASE_CHARS = 80

# Max object ids carried in a single view directive (keyword_matches /
# highlight_topic). Server keyword search already caps at 5000; this is a
# payload guard for the SSE `done` frame, mirroring that bound.
_MAX_DIRECTIVE_IDS = 5000

# Max categorical values carried in a set_metadata_filter directive's
# all_values (selected values always ride along; the client unions them).
_DIRECTIVE_ALL_VALUES_CAP = 1000

# Max stored values returned by one search_field_values call.
_FIELD_VALUE_MATCHES = 20


def _validate_metadata_filter(
    meta_fields: List[Dict[str, Any]],
    field: str,
    fmin: Optional[float],
    fmax: Optional[float],
    values: Optional[List[str]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate an apply_metadata_filter call against the dataset's metadata
    fields (as reported by get_ui_capabilities) and build the client-facing
    directive. Returns (directive, None) on success or (None, error string —
    corrective, enumerating valid options) on failure. Pure function so the
    validation gate is unit-testable without a DB session."""
    by_name = {f["name"]: f for f in meta_fields}
    spec = by_name.get(field)
    if spec is None:
        return None, (
            f"Error: '{field}' is not a metadata field. Available fields: "
            f"{sorted(by_name)}."
        )
    if spec["type"] == "numeric":
        if fmin is None and fmax is None:
            return None, (
                f"Error: '{field}' is numeric — provide `min` and/or `max` "
                f"within [{spec['min']:g}, {spec['max']:g}]."
            )
        try:
            lo = spec["min"] if fmin is None else max(float(fmin), spec["min"])
            hi = spec["max"] if fmax is None else min(float(fmax), spec["max"])
        except (TypeError, ValueError):
            return None, "Error: `min`/`max` must be numbers."
        if hi < lo:
            return None, (
                f"Error: empty range — min {lo:g} exceeds max {hi:g} for "
                f"'{field}' (data range [{spec['min']:g}, {spec['max']:g}])."
            )
        return {
            "type": "set_metadata_filter",
            "filter_kind": "numeric",
            "field": field,
            "min": lo,
            "max": hi,
            "data_min": spec["min"],
            "data_max": spec["max"],
            "rationale": f"Filtered the map to {field} between {lo:g} and {hi:g}.",
        }, None
    # Categorical field.
    if not values:
        sample = spec["values"][:20]
        return None, (
            f"Error: '{field}' is categorical — provide `values` (the values "
            f"to keep). Known values include: {sample}."
        )
    kept, unknown = _containment_value_matches(spec["values"], values)
    if not kept:
        sample = spec["values"][:20]
        return None, (
            f"Error: none of {values} are (or appear inside) values of "
            f"'{field}'. Known values include: {sample}. Use "
            f"search_field_values('{field}', <token>) to see how values are "
            "stored."
        )
    shown = ", ".join(kept[:3]) + ("…" if len(kept) > 3 else "")
    directive = {
        "type": "set_metadata_filter",
        "filter_kind": "categorical",
        "field": field,
        "values": kept,
        "all_values": spec["values"],
        "rationale": f"Filtered the map to {field}: {shown}.",
    }
    if unknown:
        # Surfaced in the tool-result string by the handler (popped before the
        # directive is emitted) so the model knows some values didn't match.
        directive["_ignored_values"] = unknown
    return directive, None


def _containment_value_matches(
    known_values: List[str], requested: List[str]
) -> Tuple[List[str], List[str]]:
    """Resolve requested categorical tokens against the STORED values of a
    metadata field. Exact case-insensitive equality wins per token; otherwise
    every stored value CONTAINING the token matches. The fallback is what
    makes list-valued fields workable: a people column stores composites like
    "['ada@example.com']" or "['a@x.com', 'b@x.com']", so the bare
    email a user asks about never equals the stored string — but it does
    appear inside it. Returns (matched stored values, first-appearance order,
    deduped; unmatched tokens)."""
    canonical = {str(v).strip().lower(): v for v in known_values}
    kept: List[str] = []
    unmatched: List[str] = []
    for raw in requested:
        token = str(raw).strip().lower()
        hit = canonical.get(token)
        if hit is not None:
            if hit not in kept:
                kept.append(hit)
            continue
        contained = [v for v in known_values if token and token in str(v).lower()]
        if contained:
            for v in contained:
                if v not in kept:
                    kept.append(v)
        else:
            unmatched.append(str(raw))
    return kept, unmatched


def _match_ids_by_value(
    rows: List[Tuple[int, Any]], target: str
) -> Tuple[List[int], Optional[str]]:
    """Match (object_id, raw_value) rows against a requested field value:
    exact case-insensitive equality first, else substring containment (the
    list-valued-field fallback — see _containment_value_matches). Returns
    (ids, 'exact' | 'containment' | None)."""
    token = (target or "").strip().lower()
    exact = [oid for oid, v in rows if str(v).strip().lower() == token]
    if exact:
        return exact, "exact"
    contained = [oid for oid, v in rows if token and token in str(v).lower()]
    if contained:
        return contained, "containment"
    return [], None


def _group_and_match_field_values(
    rows: List[Tuple[int, Any]], query: str
) -> Tuple[List[Tuple[str, List[int]]], int]:
    """Group (object_id, raw_value) rows by their stored value string, keep
    the values containing `query` (case-insensitive; empty query keeps all),
    ordered by descending chunk count then value. Returns (matches,
    total_distinct_values). Backs the search_field_values tool."""
    groups: Dict[str, List[int]] = {}
    for oid, v in rows:
        s = str(v).strip()
        if not s or s.lower() in ("nan", "none", "null"):
            continue
        groups.setdefault(s, []).append(oid)
    token = (query or "").strip().lower()
    matches = [
        (value, ids)
        for value, ids in groups.items()
        if not token or token in value.lower()
    ]
    matches.sort(key=lambda t: (-len(t[1]), t[0]))
    return matches, len(groups)


def _normalize_semantic_axes(
    x_axis: Optional[str], y_axis: Optional[str]
) -> Tuple[Optional[Tuple[str, str]], Optional[str]]:
    """Mirror the Semantic Axes panel's input rules: at least one non-empty
    phrase; a single phrase fills both axes; 'time' is only valid on x. Returns
    ((x, y), None) or (None, error)."""
    x = (x_axis or "").strip()
    y = (y_axis or "").strip()
    if not x and not y:
        return None, "Error: provide `x_axis` and/or `y_axis`."
    if len(x) > _MAX_AXIS_PHRASE_CHARS or len(y) > _MAX_AXIS_PHRASE_CHARS:
        return None, (
            f"Error: axis phrases must be ≤{_MAX_AXIS_PHRASE_CHARS} characters."
        )
    if y.lower() == "time":
        return None, "Error: 'time' is only supported as x_axis."
    if x.lower() == "time":
        if not y:
            return None, "Error: with x_axis='time', a `y_axis` phrase is required."
        return ("time", y), None
    if not x:
        x = y
    if not y:
        y = x
    return (x, y), None


def _compact_number(value: Any) -> str:
    """1234000000 → '1.2B' — compact magnitudes for region stats."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    for cut, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= cut:
            return f"{v / cut:.1f}{suffix}"
    return f"{v:g}"


def _region_stats_note(
    stats_a: Optional[Dict[str, Any]], stats_b: Optional[Dict[str, Any]]
) -> str:
    """One-line rendering of a convergence region's per-side stats (addendum
    A4) — e.g. 'A median trl 4.2; B total value_usd ≈ 1.2B'. Generic over
    whatever weight fields were configured."""
    parts: List[str] = []
    for side, stats in (("A", stats_a), ("B", stats_b)):
        for key, val in (stats or {}).items():
            if key == "count" or not isinstance(val, (int, float)):
                continue
            kind, _, field = key.partition("_")
            if kind == "total":
                parts.append(f"{side} total {field} ≈ {_compact_number(val)}")
            elif kind == "median":
                parts.append(f"{side} median {field} {val:g}")
    return "; ".join(parts)


def build_qa_tools(
    dataset_id: int,
    session: Session,
    kiosk_mode: Optional[str] = None,
    displayed_dataset_ids: Optional[List[int]] = None,
    user: Any = None,
) -> Tuple[List[ToolSpec], Any, Set[int], List[Dict[str, Any]]]:
    """Return (tool specs, dispatch fn, cited-ids set, ui_actions list). Two
    closure-captured collections ride back to the caller: `cited` (object ids
    the document tools surfaced, for map highlight + citation validation) and
    `ui_actions` (declarative view-control directives the model emitted, for
    the client to apply on the map). Both mirror the same pattern.

    `displayed_dataset_ids` is the client-reported overlay state (the primary
    dataset plus any comparative overlays currently on the map), already
    auth-checked by the endpoint. Overlay-aware tools (find_convergence) use
    it to know which second dataset to compare against; None/[] means the
    client didn't report any (single-dataset view).

    `user` is the authenticated caller (or None for an anonymous session),
    threaded from the qa-agent endpoints. The system-access tools
    (docs/spec-agentic-system-access-v2.md) scope every cross-dataset read
    to what that user could see on the homescreen (`_can_view`); anonymous
    sessions see public datasets only.

    `kiosk_mode="chat"` restricts the returned specs and dispatch to the
    document tools only (no map structure and no view-control). The
    chat-only kiosk mode has no map UI, so revealing topic labels or
    embedding-derived spatial structure would leak information the
    visitor isn't supposed to see. Document retrieval is identical
    across modes — both get semantic (`search_documents`) and keyword
    (`keyword_search`) search — so only the map/view-control tools are
    gated. Any other value (incl. None and "full") returns all tools.
    """
    cited: Set[int] = set()
    ui_actions: List[Dict[str, Any]] = []
    caps_cache: Dict[str, Any] = {}
    _lock = threading.Lock()
    # v2-engine dataset → its document store; None keeps every legacy path.
    v2 = _v2_docs(session, dataset_id)

    def _caps() -> Dict[str, Any]:
        if not caps_cache:
            caps_cache.update(_build_capabilities(session, dataset_id))
        return caps_cache

    def list_documents(args: Dict[str, Any]) -> str:
        limit = min(int(args.get("limit", LIST_LIMIT)), 500)
        offset = max(int(args.get("offset", 0)), 0)
        if v2 is not None:
            total, rows = v2.list_documents(limit, offset)
        else:
            total, rows = _legacy_list_documents(limit, offset)
        lines = []
        for oid, title in rows:
            with _lock:
                cited.add(oid)
            lines.append(f"id {oid}: {title}")
        header = f"{total} documents total; showing {len(lines)} (offset {offset})."
        return header + "\n" + "\n".join(lines)

    def _legacy_list_documents(limit: int, offset: int):
        total = (
            session.query(func.count(func.distinct(Object.title)))
            .filter(Object.dataset_id == dataset_id)
            .scalar()
        )
        rows = (
            session.query(Object.title, func.min(Object.id))
            .filter(Object.dataset_id == dataset_id)
            .group_by(Object.title)
            .order_by(Object.title)
            .offset(offset)
            .limit(limit)
            .all()
        )
        # Register surfaced ids so the model can cite documents it found by
        # listing (e.g. overview / "most recent" questions answered from
        # titles). `cited` is only the validation whitelist — the highlighted
        # set is still the subset the model actually writes [[id:N]] for, so
        # this does not over-highlight the map.
        return total, [(oid, title) for title, oid in rows]

    def _semantic_retrieval(query: str, k: int) -> str:
        """Shared semantic-retrieval core for search_documents (silent) and
        run_semantic_search (also animates the map)."""
        if v2 is not None:
            # pgvector ANN in the dataset's frozen space; one row per item
            # (an item is a document, so no chunk collapsing is needed).
            hits = v2.semantic_retrieval(query, k)
            out = []
            for oid, title, sim, snippet in hits:
                with _lock:
                    cited.add(oid)
                snippet = (snippet or "")[:SNIPPET_CHARS].replace("\n", " ")
                out.append(f"id {oid} | {title} | sim {sim:.3f}\n  {snippet}")
            if not out:
                return "No results."
            return f"{len(out)} documents (one row per document):\n" + "\n".join(out)
        q_emb = np.array(
            get_embedding_response(
                input=query, model=get_embedding_model(), task_type="RETRIEVAL_QUERY"
            )
        ).reshape(1, -1)
        objs = session.query(Object).filter(Object.dataset_id == dataset_id).all()
        scored = []
        for o in objs:
            if o.embedding is None:
                continue
            sim = cosine_similarity(q_emb, np.array(o.embedding).reshape(1, -1))[0][0]
            scored.append((o, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        # Collapse chunks into documents: the best-scoring chunk represents its
        # document, and we count how many of the document's chunks exist so the
        # model never mistakes one multi-chunk paper for several documents.
        reps: Dict[str, List[Any]] = {}
        order: List[str] = []
        for o, sim in scored:
            key = _doc_key(o.sisters, o.title)
            rep = reps.get(key)
            if rep is None:
                reps[key] = [o, sim, 1]
                order.append(key)
            else:
                rep[2] += 1
        top = [reps[key] for key in order[:k]]
        out = []
        for o, sim, n in top:
            with _lock:
                cited.add(o.id)
            snippet = (o.text or "")[:SNIPPET_CHARS].replace("\n", " ")
            chunk_note = f" | {n} chunks" if n > 1 else ""
            out.append(f"id {o.id} | {o.title} | sim {sim:.3f}{chunk_note}\n  {snippet}")
        if not out:
            return "No results."
        header = (
            f"{len(out)} documents (one row per document; a '| N chunks' note "
            "means that single document is split into N chunks):"
        )
        return header + "\n" + "\n".join(out)

    def search_documents(args: Dict[str, Any]) -> str:
        query = (args.get("query") or "").strip()
        if not query:
            return "Error: query is required."
        k = min(int(args.get("k", SEARCH_K)), 20)
        return _semantic_retrieval(query, k)

    def run_semantic_search(args: Dict[str, Any]) -> str:
        query = (args.get("query") or "").strip()
        if not query:
            return "Error: query is required."
        k = min(int(args.get("k", SEARCH_K)), 20)
        result = _semantic_retrieval(query, k)
        if result == "No results.":
            return result  # nothing to spotlight — don't move the map
        with _lock:
            ui_actions.append({
                "type": "semantic_search",
                "query": query,
                "rationale": f'Searched the map for "{query}" and moved to that region.',
            })
        return result + (
            "\n(The map is flying to this query's region with a spotlight, "
            "like the user's search bar.)"
        )

    def read_document(args: Dict[str, Any]) -> Optional[str]:
        obj_id = args.get("id")
        title = args.get("title")
        if obj_id is None and not title:
            return None  # signalled below as error
        if v2 is not None:
            try:
                found = v2.read_document(int(obj_id) if obj_id is not None else None, title)
            except (TypeError, ValueError):
                return f"No document with id {obj_id}."
            if found is None:
                return (
                    f"No document with id {obj_id}." if obj_id is not None
                    else f"No document titled {title!r}."
                )
            cite_id, doc_title, text = found
            with _lock:
                cited.add(cite_id)
            truncated = len(text) > MAX_READ_CHARS
            note = "\n\n[truncated]" if truncated else ""
            return f"# {doc_title} (id {cite_id})\n\n{text[:MAX_READ_CHARS]}{note}"
        anchor: Optional[Object] = None
        if obj_id is not None:
            anchor = (
                session.query(Object)
                .filter(Object.id == int(obj_id), Object.dataset_id == dataset_id)
                .first()
            )
            if not anchor:
                return f"No document with id {obj_id}."
            title = anchor.title
        # Reassemble the document from its sister chunks. Prefer the sister-group
        # id (authoritative document grouping) and fall back to title when the
        # anchor has no sisters (legacy rows) or only a title was given.
        if anchor is not None and anchor.sisters is not None:
            siblings = (
                session.query(Object)
                .filter(
                    Object.dataset_id == dataset_id,
                    Object.sisters == anchor.sisters,
                )
                .all()
            )
        else:
            siblings = (
                session.query(Object)
                .filter(Object.dataset_id == dataset_id, Object.title == title)
                .all()
            )
        if not siblings:
            return f"No document titled {title!r}."
        with _lock:
            for o in siblings:
                cited.add(o.id)
        text = _reassemble(siblings)
        truncated = len(text) > MAX_READ_CHARS
        body = text[:MAX_READ_CHARS]
        note = "\n\n[truncated]" if truncated else ""
        # Echo the citable id (the one passed in, or the representative min id)
        # so the model can cite this document as [[id:N]].
        cite_id = int(obj_id) if obj_id is not None else min(o.id for o in siblings)
        return f"# {title} (id {cite_id})\n\n{body}{note}"

    def get_ui_capabilities(args: Dict[str, Any]) -> str:
        return json.dumps(_caps())

    def describe_map(args: Dict[str, Any]) -> str:
        return json.dumps(_build_map_description(session, dataset_id))

    def find_topics(args: Dict[str, Any]) -> str:
        return json.dumps(_find_topics(session, dataset_id, args.get("query", "")))

    def set_timeline_range(args: Dict[str, Any]) -> str:
        caps = _caps()
        dr = caps["date_range"]
        try:
            start = _timeline_bound(args["start"], caps)
            end = _timeline_bound(args["end"], caps)
        except (KeyError, TypeError, ValueError):
            return (
                f"Error: numeric `start` and `end` ({_timeline_units(caps)}) "
                "are required."
            )
        window = _clamp_pad_window(start, end, dr)
        if window is None:
            return f"Error: requested window is outside the dataset range {dr}."
        start, end = window
        with _lock:
            ui_actions.append({
                "type": "set_timeline_range", "start": start, "end": end,
                "rationale": "Filtered the timeline to the requested window.",
            })
        return f"ok: timeline filtered to [{start}, {end}]."

    def set_color_by(args: Dict[str, Any]) -> str:
        caps = _caps()
        field = (args.get("field") or "").strip()
        opts = caps["color_by_options"]
        if field not in opts:
            return f"Error: '{field}' is not a color option. Choose one of: {opts}."
        meta = {f["name"]: f for f in caps["metadata_fields"]}
        field_type = (
            ("continuous" if meta[field]["type"] == "numeric" else "discrete")
            if field in meta else None
        )
        with _lock:
            ui_actions.append({
                "type": "set_color_by", "field": field, "field_type": field_type,
                "rationale": f"Colored the map by {field}.",
            })
        return f"ok: color-by set to {field}."

    def set_size_by(args: Dict[str, Any]) -> str:
        opts = _caps()["size_by_options"]
        field = (args.get("field") or "").strip()
        if field not in opts:
            return f"Error: '{field}' is not a size option. Choose one of: {opts}."
        field_type = None if field == "none" else "continuous"
        with _lock:
            ui_actions.append({
                "type": "set_size_by", "field": field, "field_type": field_type,
                "rationale": "Reset point sizes." if field == "none" else f"Sized the map by {field}.",
            })
        return f"ok: size-by set to {field}."

    def apply_metadata_filter(args: Dict[str, Any]) -> str:
        caps = _caps()
        field = (args.get("field") or "").strip()
        meta_fields = caps["metadata_fields"]
        # Validate categorical values against the field's FULL distinct value
        # list, not the prompt-facing capabilities sample (capped at
        # _MAX_FIELD_VALUES) — otherwise values sorted past the cap could
        # never be filtered on.
        spec = next((f for f in meta_fields if f["name"] == field), None)
        if spec is not None and spec["type"] == "categorical":
            full = _distinct_field_values(session, dataset_id, field)
            if full:
                meta_fields = [
                    {**f, "values": full} if f["name"] == field else f
                    for f in meta_fields
                ]
        directive, err = _validate_metadata_filter(
            meta_fields,
            field,
            args.get("min"),
            args.get("max"),
            args.get("values"),
        )
        if err:
            return err
        ignored = directive.pop("_ignored_values", None)
        # Bound the directive payload: keep every selected value, fill the
        # rest of all_values up to the cap (the client unions them anyway).
        all_vals = directive.get("all_values")
        if all_vals and len(all_vals) > _DIRECTIVE_ALL_VALUES_CAP:
            kept_set = set(directive["values"])
            head = [v for v in all_vals if v not in kept_set]
            head = head[: max(_DIRECTIVE_ALL_VALUES_CAP - len(kept_set), 0)]
            directive["all_values"] = sorted(set(head) | kept_set)
        with _lock:
            ui_actions.append(directive)
        note = f" Ignored unknown values: {ignored}." if ignored else ""
        return f"ok: {directive['rationale']}{note}"

    def _field_rows(field: str):
        """(rows, error): the (object_id, value) rows of one metadata field,
        or an error string for the model (no fields / unknown field / unreadable)."""
        if v2 is not None:
            names = v2.field_names()
            if not names:
                return None, "This dataset has no metadata fields."
            if field not in names:
                return None, f"Unknown field '{field}'. Available fields: {names}."
            rows = v2.field_rows(field)
            if rows is None:
                return None, f"Error: could not read field '{field}'."
            return rows, None
        try:
            table = Table(
                f"metadata-table-{dataset_id}", MetaData(), autoload_with=session.bind
            )
        except Exception:
            return None, "This dataset has no metadata fields."
        cols = [
            c.name for c in table.columns
            if c.name not in ("object_id", "dataset_id", "sisters")
        ]
        if field not in cols:
            return None, f"Unknown field '{field}'. Available fields: {sorted(cols)}."
        try:
            rows = (
                session.query(table.c["object_id"], table.c[field])
                .filter(table.c[field].isnot(None))
                .all()
            )
        except Exception:
            return None, f"Error: could not read field '{field}'."
        return rows, None

    def search_field_values(args: Dict[str, Any]) -> str:
        field = (args.get("field") or "").strip()
        query = (args.get("query") or "").strip()
        rows, error = _field_rows(field)
        if error:
            return error
        matches, total_values = _group_and_match_field_values(rows, query)
        if not matches:
            return (
                f"No stored value of '{field}' contains {query!r}. The field "
                f"has {total_values} distinct stored values. Try a shorter "
                "token (e.g. a surname instead of a full email)."
            )
        shown = matches[:_FIELD_VALUE_MATCHES]
        lines = []
        for value, ids in shown:
            docs = _distinct_document_count_for_ids(session, dataset_id, ids)
            lines.append(f"{value!r} | {docs} documents ({len(ids)} chunks)")
        more = (
            f"\n…and {len(matches) - len(shown)} more matching values."
            if len(matches) > len(shown) else ""
        )
        header = (
            f"{len(matches)} of {total_values} stored values of '{field}' "
            f"contain {query!r}:" if query else
            f"Top stored values of '{field}' ({total_values} distinct):"
        )
        return (
            header + "\n" + "\n".join(lines) + more
            + "\n(Pass a stored value — or any token inside it — to "
            "count_documents or apply_metadata_filter; both match by "
            "containment.)"
        )

    def clear_metadata_filters(args: Dict[str, Any]) -> str:
        with _lock:
            ui_actions.append({
                "type": "clear_metadata_filters",
                "rationale": "Removed all metadata filters.",
            })
        return "ok: all metadata filters cleared."

    def highlight_topic(args: Dict[str, Any]) -> str:
        try:
            cid = int(args["cluster_id"])
        except (KeyError, TypeError, ValueError):
            return "Error: integer `cluster_id` is required."
        row = next(
            (r for r in _get_hierarchy_labels(session, dataset_id)
             if r.cluster_id == cid),
            None,
        )
        if row is None:
            tops = [
                {"cluster_id": r.cluster_id, "label": r.label}
                for r in _get_topic_labels(session, dataset_id)
            ]
            return (
                f"Error: no cluster with id {cid}. Top-level topics: {tops}. "
                "Use find_topics or describe_map for sub-topic ids."
            )
        member_ids = (row.member_object_ids or [])[:_MAX_DIRECTIVE_IDS]
        with _lock:
            ui_actions.append({
                "type": "highlight_topic",
                "cluster_id": cid,
                "label": row.label,
                "object_ids": member_ids,
                "rationale": f"Highlighted the '{row.label}' cluster on the map.",
            })
        return (
            f"ok: highlighted '{row.label}' ({len(member_ids)} points; "
            "other points dim)."
        )

    def focus_object(args: Dict[str, Any]) -> str:
        try:
            oid = int(args["id"])
        except (KeyError, TypeError, ValueError):
            return "Error: integer `id` is required."
        if v2 is not None:
            title = v2.exists(oid)
            if title is None:
                return f"Error: no document with id {oid} in this dataset."
        else:
            obj = (
                session.query(Object.id, Object.title)
                .filter(Object.id == oid, Object.dataset_id == dataset_id)
                .first()
            )
            if obj is None:
                return f"Error: no document with id {oid} in this dataset."
            title = obj.title
        with _lock:
            cited.add(oid)
            ui_actions.append({
                "type": "focus_object",
                "object_id": oid,
                "rationale": f"Focused the map on '{title}'.",
            })
        return f"ok: flying to '{title}' (id {oid}) and opening its panel."

    def play_timeline(args: Dict[str, Any]) -> str:
        caps = _caps()
        if not caps.get("autoplay_supported"):
            return (
                "Error: this dataset's timeline has no dates and no numeric "
                "timeline_field — it cannot animate."
            )
        dr = caps["date_range"]
        try:
            start = _timeline_bound(args.get("start", dr["min"]), caps)
            end = _timeline_bound(args.get("end", dr["max"]), caps)
        except (TypeError, ValueError):
            return f"Error: `start` and `end` must be numbers ({_timeline_units(caps)})."
        if end < start:
            start, end = end, start
        start = max(start, dr["min"])
        end = min(end, dr["max"])
        if start >= end:
            return f"Error: requested window is outside the dataset range {dr}."
        with _lock:
            ui_actions.append({
                "type": "play_timeline",
                "start": start,
                "end": end,
                "rationale": "Animating the map through time.",
            })
        return f"ok: timeline will sweep from {start} to {end}."

    def set_semantic_axes(args: Dict[str, Any]) -> str:
        axes, err = _normalize_semantic_axes(
            args.get("x_axis"), args.get("y_axis")
        )
        if err:
            return err
        x, y = axes
        with _lock:
            ui_actions.append({
                "type": "set_semantic_axes",
                "x_axis": x,
                "y_axis": y,
                "rationale": (
                    f"Re-plotted the map on semantic axes: time (x) vs '{y}' (y)."
                    if x == "time"
                    else f"Re-plotted the map on semantic axes: '{x}' (x) vs '{y}' (y)."
                ),
            })
        return (
            f"ok: the map is re-plotting every point on x={x!r}, y={y!r}. "
            "Points move to (similarity-to-x, similarity-to-y) coordinates; "
            "the user can undo or reset this."
        )

    def set_clustering_view(args: Dict[str, Any]) -> str:
        caps = _caps()
        method = (args.get("method") or "").strip().lower()
        opts = caps.get("cluster_methods") or []
        if method not in opts:
            return f"Error: '{method}' is not available. Choose one of: {opts}."
        with _lock:
            ui_actions.append({
                "type": "set_clustering_view",
                "method": method,
                "rationale": f"Switched the map's clustering view to {method}.",
            })
        return f"ok: clustering view set to {method}."

    def reset_view(args: Dict[str, Any]) -> str:
        with _lock:
            ui_actions.append({
                "type": "reset_view",
                "rationale": "Reset the map to its default view.",
            })
        return (
            "ok: the map resets to its default view (full timeline, no "
            "filters, no highlights, default layout)."
        )

    def rank_documents_by_field(args: Dict[str, Any]) -> str:
        caps = _caps()
        field = (args.get("field") or "").strip()
        order = (args.get("order") or "desc").strip().lower()
        reverse = order != "asc"
        try:
            limit = min(max(int(args.get("limit", 10)), 1), 50)
        except (TypeError, ValueError):
            limit = 10

        # Rank by date (Object.date) — answers newest/oldest.
        if field in ("date", "time", "_date"):
            if not caps.get("has_dates"):
                return "Error: this dataset has no dates to rank by."
            ranked: List[Tuple[int, Optional[str], Any]] = []
            if v2 is not None:
                ranked = list(v2.dated_documents(reverse, limit))
            else:
                rows = (
                    session.query(Object.id, Object.title, Object.date, Object.sisters)
                    .filter(Object.dataset_id == dataset_id, Object.date.isnot(None))
                    .all()
                )
                rows_sorted = sorted(rows, key=lambda r: r[2], reverse=reverse)
                # Dedupe to one row per document (best-ranked chunk wins) so a
                # multi-chunk paper isn't returned several times as if distinct.
                seen_keys: Set[str] = set()
                for oid, title, d, sisters in rows_sorted:
                    key = _doc_key(sisters, title)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    ranked.append((oid, title, d))
                    if len(ranked) >= limit:
                        break
            out = []
            ms_values: List[int] = []
            for oid, title, d in ranked:
                with _lock:
                    cited.add(oid)
                ms = int(d.timestamp() * 1000)
                ms_values.append(ms)
                out.append(f"id {oid} | {title} | {d.date().isoformat()}")
            # Recency questions should shorten the map's timeline to exactly the
            # ranked items. Emit the directive here (full mode only) rather than
            # relying on the model to make a second set_timeline_range call —
            # this guarantees "the N most recent" filters the slider. The
            # chat-only mode has no map, so it never emits view directives.
            note = ""
            if kiosk_mode != "chat" and ms_values:
                win = _clamp_pad_window(min(ms_values), max(ms_values), caps["date_range"])
                if win:
                    with _lock:
                        ui_actions.append({
                            "type": "set_timeline_range",
                            "start": win[0], "end": win[1],
                            "rationale": (
                                f"Filtered the timeline to the {len(out)} "
                                f"{'newest' if reverse else 'oldest'} items."
                            ),
                        })
                    note = "\n(Filtered the map's timeline to these items.)"
            return (
                f"Top {len(out)} by date ({'newest' if reverse else 'oldest'} first):\n"
                + "\n".join(out)
                + note
            )

        # Rank by a numeric metadata field — answers largest/smallest/most/least.
        numeric_fields = {
            f["name"] for f in caps["metadata_fields"] if f["type"] == "numeric"
        }
        if field not in numeric_fields:
            return (
                f"Error: '{field}' is not a numeric field to rank by. Numeric "
                f"fields: {sorted(numeric_fields)}. Use field='date' for recency."
            )
        rows, error = _field_rows(field)
        if error:
            return error
        parsed: List[Tuple[int, float]] = []
        for oid, val in rows:
            try:
                f = float(val)
                if math.isfinite(f):
                    parsed.append((oid, f))
            except (TypeError, ValueError):
                continue
        if not parsed:
            return f"Error: no numeric values found for '{field}'."
        parsed.sort(key=lambda x: x[1], reverse=reverse)
        # Map every candidate object to its (title, document key) so chunks of
        # the same document collapse — otherwise the top-N can be N chunks of
        # one big file rather than N distinct documents.
        if v2 is not None:
            info = {oid: (title, None) for oid, title in v2.titles([oid for oid, _ in parsed]).items()}
        else:
            info_rows = (
                session.query(Object.id, Object.title, Object.sisters)
                .filter(Object.dataset_id == dataset_id)
                .all()
            )
            info = {r[0]: (r[1], r[2]) for r in info_rows}
        seen_keys: Set[str] = set()
        out = []
        for oid, val in parsed:
            title, sisters = info.get(oid, (None, None))
            key = _doc_key(sisters, title)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            with _lock:
                cited.add(oid)
            out.append(f"id {oid} | {title or '?'} | {field}={val:g}")
            if len(out) >= limit:
                break
        return (
            f"Top {len(out)} by {field} ({'largest' if reverse else 'smallest'} first):\n"
            + "\n".join(out)
        )

    def keyword_search(args: Dict[str, Any]) -> str:
        query_str = (args.get("query") or "").strip()
        if not query_str:
            return "Error: query is required."
        try:
            limit = min(max(int(args.get("limit", 20)), 1), 100)
        except (TypeError, ValueError):
            limit = 20
        if v2 is not None:
            hits = v2.keyword_matches(query_str, limit)
            matching_ids = [oid for oid, _ in hits]
            ordered = [(oid, title, None) for oid, title in hits]
        else:
            matching_ids = ObjectTable().get_ids_by_keyword(
                session, dataset_id, query_str, limit=limit
            )
            rows = (
                session.query(Object.id, Object.title, Object.sisters)
                .filter(Object.dataset_id == dataset_id, Object.id.in_(matching_ids))
                .all()
            ) if matching_ids else []
            by_id = {r[0]: r for r in rows}
            ordered = [by_id[i] for i in matching_ids if i in by_id]
        if not matching_ids:
            return f"No documents contain {query_str!r}."
        # Collapse matching chunks into documents so the count is documents,
        # not chunks (one paper can match the phrase in several chunks).
        groups = _group_documents([(r[0], r[1], r[2]) for r in ordered])
        lines = []
        for g in groups:
            with _lock:
                cited.add(g["rep_id"])
            note = (
                f" ({g['chunk_count']} matching chunks)"
                if g["chunk_count"] > 1 else ""
            )
            lines.append(f"id {g['rep_id']} | {g['title']}{note}")
        map_note = ""
        # Optional map reflection, mirroring the search bar's Keyword mode
        # (matching points keep their color, everything else dims). Only in
        # the full mode — the chat-only mode has no map and no view directives.
        if args.get("show_on_map") and kiosk_mode != "chat":
            with _lock:
                ui_actions.append({
                    "type": "keyword_matches",
                    "query": query_str,
                    "object_ids": matching_ids[:_MAX_DIRECTIVE_IDS],
                    "rationale": f'Highlighted documents containing "{query_str}".',
                })
            map_note = "\n(Matching points are highlighted on the map; others dim.)"
        return (
            f"{len(groups)} documents contain {query_str!r} "
            f"(across {len(ordered)} matching chunks):\n" + "\n".join(lines)
            + map_note
        )

    def count_documents(args: Dict[str, Any]) -> str:
        """Count distinct DOCUMENTS, optionally filtered to those whose metadata
        `field` equals `value`. Grouping is by sister-group id, so a document
        split into many chunks counts once — this is the authoritative answer to
        'how many documents/papers/files…' questions that counting search or
        list rows would over-count."""
        field = (args.get("field") or "").strip()
        value = (args.get("value") or "").strip()
        if not field:
            total = _distinct_document_count(session, dataset_id)
            return (
                f"{total} distinct documents in the collection "
                "(chunks grouped by their source document)."
            )
        rows, error = _field_rows(field)
        if error:
            return error.replace("has no metadata fields.", "has no metadata fields to filter on.")
        if not value:
            names = v2.field_names() if v2 is not None else sorted(
                {c for c in (f["name"] for f in _metadata_fields(session, dataset_id))}
            )
            return (
                f"Provide a `value` to count documents where {field} equals it "
                "(case-insensitive), e.g. value='Jane Doe'. Available fields: "
                f"{names}."
            )
        match_ids, match_mode = _match_ids_by_value(rows, value)
        if not match_ids:
            return (
                f"No documents have {field} = {value!r}, even matching by "
                f"containment inside the stored values. Use "
                f"search_field_values('{field}', <shorter token>) to see how "
                "this field's values are actually stored."
            )
        if v2 is not None:
            info = [(oid, title, None) for oid, title in v2.titles(match_ids).items()]
        else:
            info = (
                session.query(Object.id, Object.title, Object.sisters)
                .filter(Object.dataset_id == dataset_id, Object.id.in_(match_ids))
                .all()
            )
        groups = _group_documents([(r[0], r[1], r[2]) for r in info])
        examples = []
        for g in groups[:10]:
            with _lock:
                cited.add(g["rep_id"])
            examples.append(f"id {g['rep_id']} | {g['title']}")
        more = f"\n…and {len(groups) - 10} more." if len(groups) > 10 else ""
        # Containment matches happen when the field stores list-valued
        # composites (e.g. "['a@x.com', 'b@x.com']"); say so, so the model
        # reports the match confidently instead of doubting the field.
        mode_note = (
            f" (matched {value!r} INSIDE the stored values — this field "
            "stores list/composite values)"
            if match_mode == "containment" else ""
        )
        return (
            f"{len(groups)} distinct documents have {field} = {value!r}"
            f"{mode_note} (found across {len(match_ids)} chunks):\n"
            + "\n".join(examples)
            + more
        )

    def find_convergence(args: Dict[str, Any]) -> str:
        """Convergence Lens for the agent (spec §5.2): compute the labeled
        convergence (or gap) regions between the primary dataset and the one
        comparative overlay the client reports as displayed. Never raises —
        every failure comes back as an informative string for the model."""
        mode = (args.get("mode") or "convergence").strip().lower()
        if mode not in ("convergence", "gap"):
            return "Error: mode must be 'convergence' or 'gap'."
        weight_by = (args.get("weight_by") or "none").strip().lower()
        if weight_by not in ("none", "value", "trl", "both"):
            return "Error: weight_by must be 'none', 'value', 'trl' or 'both'."
        rank_arg = (args.get("rank_by") or "").strip().lower() or None
        if rank_arg and rank_arg not in ("score", "value", "value_trl"):
            return "Error: rank_by must be 'score', 'value' or 'value_trl'."
        try:
            top_n = min(max(int(args.get("top_n", 8)), 1), 25)
        except (TypeError, ValueError):
            top_n = 8
        overlays = [
            d for d in (displayed_dataset_ids or []) if d != dataset_id
        ]
        if not overlays:
            return (
                "Only one dataset is displayed on the map, so there is "
                "nothing to converge with. Ask the user to add a comparative "
                "dataset (the Add Comparative Dataset panel) and then ask "
                "again."
            )
        if len(overlays) > 1:
            return (
                "More than two datasets are displayed; convergence analysis "
                "currently supports exactly two. Ask the user to keep a "
                "single comparative overlay and try again."
            )
        # Lazy imports: convergence pulls scipy, which the lightweight test
        # stubs (and the chat-only mode) never need at module import time.
        import convergence as convergence_mod
        from shared.database.dataset_table import DatasetTable

        try:
            dataset_table = DatasetTable()
            dataset_a = dataset_table.get_record_by_id(session, dataset_id)
            dataset_b = dataset_table.get_record_by_id(session, overlays[0])
            if dataset_a is None or dataset_b is None:
                return "Error: one of the displayed datasets no longer exists."
            if v2 is not None:
                # A v2 primary's shared 2D space is its promoted projection;
                # the overlay (either engine) is placed with its model.
                import serving_v2

                reducer = serving_v2._promoted_projection(session, dataset_id)
            else:
                reducer = dataset_table.get_primary_reducer(session, dataset_a)
            if reducer is None:
                return (
                    "Error: the primary dataset has no layout yet (still "
                    "processing?), so no shared 2D space exists to compare in."
                )
            # Addendum A4: weight_by maps onto the opportunity preset, per
            # side — detection + graceful degradation live in expand_preset.
            weight_a = weight_b = None
            warnings: List[str] = []
            preset_rank = None
            if weight_by != "none":
                sides = {
                    "value": ("b",), "trl": ("a",), "both": ("a", "b"),
                }[weight_by]
                weight_a, weight_b, preset_rank, warnings = (
                    convergence_mod.expand_preset(
                        session, dataset_a, dataset_b,
                        convergence_mod.PRESET_OPPORTUNITY, sides=sides,
                    )
                )
            params = convergence_mod.ConvergenceParams(
                mode=mode, top_n=top_n, include_labels=True,
                weight_a=weight_a, weight_b=weight_b,
                rank_by=rank_arg or preset_rank or "score",
            )
            payload = convergence_mod.get_or_compute_convergence(
                session, dataset_a, dataset_b, reducer, params,
                label_fn=convergence_mod.default_label_fn,
                warnings=warnings,
            )
        except convergence_mod.ConvergenceError as exc:
            return f"Error: {exc}"
        except Exception as exc:
            logger.error(
                f"[find_convergence] datasets {dataset_id}/{overlays[0]}: {exc}"
            )
            return f"Error: convergence computation failed ({exc})."

        name_a = getattr(dataset_a, "name", None) or f"dataset {dataset_a.id}"
        name_b = getattr(dataset_b, "name", None) or f"dataset {dataset_b.id}"
        regions = payload.get("regions") or []
        if not regions:
            if mode == "gap":
                return (
                    f"No gap regions found — '{name_b}' appears to cover "
                    f"everywhere '{name_a}' is dense."
                )
            return (
                f"No convergence regions found — '{name_a}' and '{name_b}' "
                "do not co-locate anywhere with semantic alignment. Their "
                "overlap may be too sparse, or the datasets genuinely cover "
                "different ground."
            )

        def _item_lines(items: List[Dict[str, Any]]) -> str:
            parts = []
            for item in (items or [])[:5]:
                oid = item.get("object_id")
                with _lock:
                    cited.add(int(oid))
                parts.append(f"id {oid} '{item.get('title') or '?'}'")
            return "; ".join(parts) if parts else "(none nearby)"

        lines = []
        for region in regions:
            lines.append(
                f"{region['id']}. {region.get('label') or 'unlabeled region'} "
                f"(score {region.get('score', 0):.2f})"
            )
            synthesis = region.get("synthesis")
            if synthesis:
                lines.append(f"   {synthesis}")
            stats_note = _region_stats_note(
                region.get("stats_a"), region.get("stats_b")
            )
            if stats_note:
                lines.append(f"   {stats_note}")
            lines.append(f"   {name_a}: {_item_lines(region.get('items_a'))}")
            lines.append(f"   {name_b}: {_item_lines(region.get('items_b'))}")
        default_rationale = (
            f"Highlighted where '{name_a}' is dense but '{name_b}' has no "
            "coverage (gap mode)."
            if mode == "gap"
            else f"Highlighted where '{name_a}' and '{name_b}' converge."
        )
        rationale = str(args.get("rationale") or "").strip() or default_rationale
        with _lock:
            ui_actions.append({
                "type": "show_convergence",
                "mode": mode,
                # Lets the client mirror the weighting on its own heatmap
                # fetch (Opportunity mode), so the map matches the analysis.
                "weight_by": weight_by,
                "rationale": rationale,
            })
        kind = "gap (dense in A, absent in B)" if mode == "gap" else "convergence"
        notes = ""
        if payload.get("warnings"):
            notes += "\nNotes: " + " ".join(str(w) for w in payload["warnings"])
        if weight_by != "none":
            notes += (
                "\n(Value/readiness figures come from dataset metadata that "
                "is itself model-estimated — present them as "
                "order-of-magnitude estimates, never exact numbers.)"
            )
        return (
            f"{len(regions)} {kind} regions between A='{name_a}' and "
            f"B='{name_b}', strongest first:\n" + "\n".join(lines) + notes +
            "\n(The map's Convergence Lens heatmap is switching on to show "
            "these regions.)"
        )

    # --- System-wide read-only access (docs/spec-agentic-system-access-v2.md)

    def _get_dataset(ds_id: Optional[Any] = None, slug: Optional[str] = None) -> Optional[Dataset]:
        """Resolve a Dataset row by id or slug; default to the current one."""
        if ds_id is not None:
            try:
                return session.query(Dataset).filter(Dataset.id == int(ds_id)).first()
            except (TypeError, ValueError):
                return None
        if slug:
            return session.query(Dataset).filter(Dataset.slug == str(slug).strip()).first()
        return session.query(Dataset).filter(Dataset.id == dataset_id).first()

    def _visible_or_error(ds: Optional[Dataset]) -> Optional[str]:
        if ds is None:
            return "Error: no dataset with that id/slug."
        if not _can_view(ds, user):
            # Same shape as a 404: don't confirm that a hidden dataset exists.
            return "Error: no dataset with that id/slug."
        return None

    def list_datasets(args: Dict[str, Any]) -> str:
        try:
            limit = min(max(int(args.get("limit", DATASET_LIST_LIMIT)), 1), 200)
        except (TypeError, ValueError):
            limit = DATASET_LIST_LIMIT
        rows = session.query(Dataset).all()
        visible = [d for d in rows if _can_view(d, user)]
        # Current dataset first, then newest first.
        visible.sort(
            key=lambda d: (
                d.id != dataset_id,
                -(d.created_at.timestamp() if d.created_at else 0),
            )
        )
        counts = dict(
            session.query(Object.dataset_id, func.count(Object.id))
            .group_by(Object.dataset_id)
            .all()
        )
        v2_counts: Dict[int, int] = {}
        if any(_is_v2(d) for d in visible):
            # The v2 plane may be absent (legacy-only deployment, stubbed
            # test env) — degrade to a 0 count, not a failed listing.
            try:
                from shared.database.v2.models import Item

                v2_counts = dict(
                    session.query(Item.dataset_id, func.count(Item.id))
                    .filter(Item.lifecycle == "active")
                    .group_by(Item.dataset_id)
                    .all()
                )
            except Exception:
                pass
        shown = visible[:limit]
        out = []
        for d in shown:
            row = _dataset_summary(d, user, current_dataset_id=dataset_id)
            row["object_count"] = (
                v2_counts.get(d.id, 0) if _is_v2(d) else counts.get(d.id, 0)
            )
            out.append(row)
        payload: Dict[str, Any] = {
            "visible_count": len(visible),
            "shown": len(shown),
            "signed_in": user is not None,
            "datasets": out,
        }
        if len(shown) < len(visible):
            payload["note"] = f"Truncated to {limit}; pass a higher limit for more."
        return json.dumps(payload)

    def get_dataset_info(args: Dict[str, Any]) -> str:
        ds = _get_dataset(args.get("dataset_id"), args.get("slug"))
        err = _visible_or_error(ds)
        if err:
            return err
        info = _dataset_summary(ds, user, current_dataset_id=dataset_id)
        info["description"] = getattr(ds, "description", None)
        info["settings"] = _safe_settings(ds)
        if _is_v2(ds):
            try:
                from shared.database.v2.models import Item

                info["document_count"] = (
                    session.query(func.count(Item.id))
                    .filter(Item.dataset_id == ds.id, Item.lifecycle == "active")
                    .scalar()
                ) or 0
            except Exception:
                pass
        else:
            info["chunk_count"] = (
                session.query(func.count(Object.id))
                .filter(Object.dataset_id == ds.id)
                .scalar()
            ) or 0
            info["document_count"] = (
                session.query(func.count(func.distinct(Object.title)))
                .filter(Object.dataset_id == ds.id)
                .scalar()
            ) or 0
            info["topic_label_count"] = (
                session.query(func.count(ClusterLabel.id))
                .filter(ClusterLabel.dataset_id == ds.id)
                .scalar()
            ) or 0
        # Live-source detail is OWNER-ONLY, matching GET /dataset/{id}/source
        # (main.py: _require_owner_of_live_dataset). `source_ref` is a branch /
        # path name that can name a private repo, an internal project, or a
        # customer, so it must not leak to non-owners of a public dataset —
        # only the coarse `source_type` (already in the summary) is public.
        if ds.source_type and _is_owner(ds, user):
            info["live_source"] = {
                "source_type": ds.source_type,
                "source_ref": getattr(ds, "source_ref", None),
                "last_synced_at": (
                    ds.last_synced_at.isoformat() if getattr(ds, "last_synced_at", None) else None
                ),
                "sync_interval_seconds": getattr(ds, "sync_interval_seconds", None),
                "sync_paused": bool(getattr(ds, "sync_paused", False)),
                "has_auth_token": bool(getattr(ds, "auth_secret_ciphertext", None)),
            }
        return json.dumps(info)

    def get_processing_status(args: Dict[str, Any]) -> str:
        ds = _get_dataset(args.get("dataset_id"))
        err = _visible_or_error(ds)
        if err:
            return err
        payload: Dict[str, Any] = {
            "dataset_id": ds.id,
            "name": ds.name,
            "status": ds.status,
            "engine": "v2" if _is_v2(ds) else "legacy",
        }
        if _is_v2(ds):
            # v2 execution plane: the job table + per-dataset event feed —
            # the processing server's 12-step pipeline doesn't run for v2.
            try:
                from shared.events import latest_events
                from shared.jobs.status import dataset_job_summary

                payload["jobs"] = dataset_job_summary(session, ds.id)
                payload["recent_events"] = [
                    {
                        "seq": e.seq,
                        "type": e.type,
                        "created_at": e.created_at.isoformat() if e.created_at else None,
                    }
                    for e in latest_events(session, ds.id, limit=5)
                ]
            except Exception as exc:
                payload["progress_note"] = (
                    f"Job/event feed unavailable ({exc.__class__.__name__})."
                )
        else:
            proc_url = os.environ.get(
                "PROCESSING_SERVER_URL", "http://processing-server:8766"
            )
            try:
                import requests  # lazy: keeps agentic_qa importable without it

                resp = requests.get(f"{proc_url}/progress/{ds.id}", timeout=5)
                if resp.status_code == 200:
                    payload["progress"] = resp.json()
            except Exception as exc:
                payload["progress_note"] = (
                    f"Processing server unreachable ({exc.__class__.__name__})."
                )
        return json.dumps(payload)

    def get_system_info(args: Dict[str, Any]) -> str:
        # Lazy import: the role getters live in settings (they consult the
        # homescreen AI Settings DB cache + env, see CLAUDE.md).
        from shared.ai_client.settings import get_chat_provider, get_embedding_provider

        info: Dict[str, Any] = {
            "chat": {"provider": get_chat_provider(), "model": get_chat_model()},
            "embedding": {
                "provider": get_embedding_provider(),
                "model": get_embedding_model(),
            },
            "topic_mode": os.environ.get("TOPIC_MODE", "bottom_up"),
            "clustering_method": os.environ.get("CLUSTERING_METHOD", "kmeans"),
            "object_storage": os.environ.get("OBJECT_STORAGE_TYPE", "minio"),
            # Both engines are always available; a dataset opts into v2 at
            # upload time (settings.engine == "v2").
            "engines": {"legacy": True, "v2": True},
            "services": {
                "app_server": "REST API (this service)",
                "processing_server": os.environ.get(
                    "PROCESSING_SERVER_URL", "http://processing-server:8766"
                ),
            },
        }
        try:
            rows = session.query(Dataset).all()
            visible = [d for d in rows if _can_view(d, user)]
            info["dataset_count"] = len(visible)
            info["v2_dataset_count"] = sum(1 for d in visible if _is_v2(d))
        except Exception:
            pass  # counts are a bonus — never fail the whole info read
        return json.dumps(info)

    def search_other_dataset(args: Dict[str, Any]) -> str:
        if args.get("dataset_id") is None:
            return "Error: dataset_id is required (see list_datasets)."
        ds = _get_dataset(args.get("dataset_id"))
        err = _visible_or_error(ds)
        if err:
            return err
        if ds.id == dataset_id:
            return "That is the current dataset — use search_documents instead."
        query = (args.get("query") or "").strip()
        if not query:
            return "Error: query is required."
        try:
            k = min(max(int(args.get("k", CROSS_SEARCH_K)), 1), 10)
        except (TypeError, ValueError):
            k = CROSS_SEARCH_K
        header = (
            f"results from dataset {ds.id} ('{ds.name}') — NOT citable with "
            "[[id:N]]; refer to them by dataset + title:"
        )
        if _is_v2(ds):
            # v2: ANN in the dataset's frozen embedding space — the query is
            # embedded with the space's own provider/model, so a model
            # mismatch is impossible by construction.
            import serving_v2

            try:
                rows = serving_v2.search_items(session, ds.id, query, k=k)
            except serving_v2.V2SearchNotReady:
                return (
                    f"Error: dataset {ds.id} ('{ds.name}') has no ready "
                    "embedding space yet (still processing or not migrated) "
                    f"— try get_processing_status({ds.id})."
                )
            except ValueError as exc:
                return f"Error: {exc}"
            if not rows:
                return "No results."
            snippets = serving_v2.get_first_chunk_texts(
                session, [r["item_id"] for r in rows]
            )
            out = []
            for r in rows:
                snippet = (snippets.get(r["item_id"]) or "")[:SNIPPET_CHARS].replace("\n", " ")
                out.append(
                    f"id {r['wire_id']} | {r['title']} | sim {r['score']:.3f}\n  {snippet}"
                )
            return f"{len(out)} documents — " + header + "\n" + "\n".join(out)
        # Legacy: cross-dataset semantic search only makes sense when the
        # target was embedded with the SAME model the current deployment
        # embeds queries with — otherwise the two vector spaces are unrelated
        # and cosine similarity is noise. A dataset records its embedding
        # model in settings; when that lock exists and disagrees, refuse up
        # front rather than returning confident-looking garbage.
        current_model = get_embedding_model()
        locked_model = (getattr(ds, "settings", None) or {}).get("embedding_model")
        if locked_model and current_model and locked_model != current_model:
            return (
                f"Error: dataset {ds.id} ('{ds.name}') was embedded with "
                f"'{locked_model}', but this deployment embeds with "
                f"'{current_model}'. Cross-dataset semantic search needs a "
                "matching model — use read_other_document by title instead."
            )
        q_emb = np.array(
            get_embedding_response(
                input=query, model=current_model, task_type="RETRIEVAL_QUERY"
            )
        ).reshape(1, -1)
        q_dim = q_emb.shape[1]
        objs = session.query(Object).filter(Object.dataset_id == ds.id).all()
        if not objs:
            return f"Dataset {ds.id} ('{ds.name}') has no documents (status: {ds.status})."
        scored = []
        for o in objs:
            if o.embedding is None:
                continue
            # A dimension mismatch is a definitive model incompatibility the
            # settings check above can miss (older datasets with no locked
            # model). Detect it precisely instead of a blanket except that
            # would also swallow unrelated errors as "incompatible model".
            if len(o.embedding) != q_dim:
                return (
                    f"Error: dataset {ds.id} ('{ds.name}') was embedded with a "
                    f"different model (vector dimension {len(o.embedding)} vs "
                    f"{q_dim} here), so semantic search across it isn't possible. "
                    "Try read_other_document by title instead."
                )
            sim = cosine_similarity(q_emb, np.array(o.embedding).reshape(1, -1))[0][0]
            scored.append((o, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        # Collapse chunks to documents exactly like search_documents, but do
        # NOT register ids into `cited`: citation markers and map highlights
        # only resolve inside the current dataset.
        reps: Dict[str, List[Any]] = {}
        order: List[str] = []
        for o, sim in scored:
            key = _doc_key(o.sisters, o.title)
            rep = reps.get(key)
            if rep is None:
                reps[key] = [o, sim, 1]
                order.append(key)
            else:
                rep[2] += 1
        top = [reps[key] for key in order[:k]]
        out = []
        for o, sim, n in top:
            snippet = (o.text or "")[:SNIPPET_CHARS].replace("\n", " ")
            chunk_note = f" | {n} chunks" if n > 1 else ""
            out.append(f"id {o.id} | {o.title} | sim {sim:.3f}{chunk_note}\n  {snippet}")
        if not out:
            return "No results."
        return f"{len(out)} documents — " + header + "\n" + "\n".join(out)

    def read_other_document(args: Dict[str, Any]) -> str:
        if args.get("dataset_id") is None:
            return "Error: dataset_id is required (see list_datasets)."
        ds = _get_dataset(args.get("dataset_id"))
        err = _visible_or_error(ds)
        if err:
            return err
        if ds.id == dataset_id:
            return "That is the current dataset — use read_document instead."
        obj_id = args.get("id")
        title = args.get("title")
        if obj_id is None and not title:
            return "Error: provide either `id` or `title`."
        if _is_v2(ds):
            import serving_v2

            if obj_id is not None:
                try:
                    obj_id = int(obj_id)
                except (TypeError, ValueError):
                    return f"No document with id {obj_id} in dataset {ds.id}."
                if not serving_v2.is_v2_wire_id(obj_id):
                    return (
                        "Error: use the id returned by search_other_dataset "
                        "(v2 document ids are large wire ids)."
                    )
                detail = serving_v2.get_object_detail(session, obj_id)
            else:
                from shared.database.v2.models import Item

                item = (
                    session.query(Item)
                    .filter(
                        Item.dataset_id == ds.id,
                        Item.title == title,
                        Item.lifecycle == "active",
                    )
                    .first()
                )
                if item is None:
                    return f"No document titled {title!r} in dataset {ds.id}."
                detail = serving_v2.get_object_detail(
                    session, serving_v2.to_wire_id(item.id)
                )
            # get_object_detail is NOT dataset-filtered, so re-verify the
            # owning dataset: a wire id belonging to some other (possibly
            # hidden) dataset must read as a plain miss, not as a door.
            if detail is None or detail[1] != ds.id:
                if obj_id is not None:
                    return f"No document with id {obj_id} in dataset {ds.id}."
                return f"No document titled {title!r} in dataset {ds.id}."
            payload = detail[0]
            # Deliberately NOT added to `cited` — foreign ids must never
            # enter the citation whitelist or the map-highlight set.
            text = payload.get("text") or ""
            truncated = len(text) > MAX_READ_CHARS
            note = "\n\n[truncated]" if truncated else ""
            return (
                f"# {payload.get('title')} (dataset {ds.id} '{ds.name}' — "
                f"not citable)\n\n{text[:MAX_READ_CHARS]}{note}"
            )
        anchor: Optional[Object] = None
        if obj_id is not None:
            try:
                anchor = (
                    session.query(Object)
                    .filter(Object.id == int(obj_id), Object.dataset_id == ds.id)
                    .first()
                )
            except (TypeError, ValueError):
                anchor = None
            if not anchor:
                return f"No document with id {obj_id} in dataset {ds.id}."
            title = anchor.title
        if anchor is not None and anchor.sisters is not None:
            siblings = (
                session.query(Object)
                .filter(Object.dataset_id == ds.id, Object.sisters == anchor.sisters)
                .all()
            )
        else:
            siblings = (
                session.query(Object)
                .filter(Object.dataset_id == ds.id, Object.title == title)
                .all()
            )
        if not siblings:
            return f"No document titled {title!r} in dataset {ds.id}."
        # Deliberately NOT added to `cited` — foreign ids must never enter the
        # citation whitelist or the map-highlight set.
        text = _reassemble(siblings)
        truncated = len(text) > MAX_READ_CHARS
        body = text[:MAX_READ_CHARS]
        note = "\n\n[truncated]" if truncated else ""
        return (
            f"# {title} (dataset {ds.id} '{ds.name}' — not citable)\n\n{body}{note}"
        )

    def open_panel(args: Dict[str, Any]) -> str:
        panel = (args.get("panel") or "").strip()
        if panel not in _OPENABLE_PANELS:
            return f"Error: unknown panel '{panel}'. Choose one of: {list(_OPENABLE_PANELS)}."
        with _lock:
            ui_actions.append({
                "type": "open_panel",
                "panel": panel,
                "rationale": f"Opened the {panel.replace('_', ' ')} panel.",
            })
        return f"ok: opened the {panel} panel."

    def navigate_to_dataset(args: Dict[str, Any]) -> str:
        if args.get("dataset_id") is None:
            return "Error: dataset_id is required (see list_datasets)."
        ds = _get_dataset(args.get("dataset_id"))
        err = _visible_or_error(ds)
        if err:
            return err
        if ds.id == dataset_id:
            return "That is the dataset already open."
        with _lock:
            ui_actions.append({
                "type": "navigate_to_dataset",
                "dataset_id": ds.id,
                "slug": ds.slug,
                "dataset_name": ds.name,
                "rationale": f"Opening dataset '{ds.name}'.",
            })
        return (
            f"ok: the browser will navigate to dataset '{ds.name}' "
            "when this answer is delivered."
        )

    handlers = {
        "list_documents": list_documents,
        "search_documents": search_documents,
        "run_semantic_search": run_semantic_search,
        "read_document": read_document,
        "count_documents": count_documents,
        "search_field_values": search_field_values,
        "get_ui_capabilities": get_ui_capabilities,
        "describe_map": describe_map,
        "find_topics": find_topics,
        "set_timeline_range": set_timeline_range,
        "set_color_by": set_color_by,
        "set_size_by": set_size_by,
        "apply_metadata_filter": apply_metadata_filter,
        "clear_metadata_filters": clear_metadata_filters,
        "highlight_topic": highlight_topic,
        "focus_object": focus_object,
        "play_timeline": play_timeline,
        "set_semantic_axes": set_semantic_axes,
        "set_clustering_view": set_clustering_view,
        "reset_view": reset_view,
        "rank_documents_by_field": rank_documents_by_field,
        "keyword_search": keyword_search,
        "find_convergence": find_convergence,
        # System-wide read-only access (docs/spec-agentic-system-access-v2.md):
        "list_datasets": list_datasets,
        "get_dataset_info": get_dataset_info,
        "get_processing_status": get_processing_status,
        "get_system_info": get_system_info,
        "search_other_dataset": search_other_dataset,
        "read_other_document": read_other_document,
        "open_panel": open_panel,
        "navigate_to_dataset": navigate_to_dataset,
    }

    # Chat-only kiosk mode: hide the map tools (get_ui_capabilities,
    # describe_map, set_*) from both the schema the model sees and the
    # dispatch table. Defense-in-depth — even if a cached or adversarial
    # tool call slips through, the dispatcher returns "Unknown tool" for
    # anything outside the whitelist. Both modes share the same document
    # retrieval surface: `keyword_search` is in `_CHAT_ONLY_TOOL_NAMES`
    # so the chat-only mode gets semantic AND keyword retrieval, just like the
    # map-augmented mode — only the spatial/view-control tools differ.
    if kiosk_mode == "chat":
        specs = [s for s in _TOOL_SPECS if s.name in _CHAT_ONLY_TOOL_NAMES]
        handlers = {
            name: fn for name, fn in handlers.items()
            if name in _CHAT_ONLY_TOOL_NAMES
        }
    else:
        specs = _TOOL_SPECS

    def dispatch(call: ToolCall) -> ToolResult:
        handler = handlers.get(call.name)
        if handler is None:
            return ToolResult(call.id, f"Unknown tool: {call.name}", is_error=True)
        result = handler(call.input or {})
        if result is None:
            return ToolResult(
                call.id, "Error: provide either `id` or `title`.", is_error=True
            )
        return ToolResult(call.id, result)

    return specs, dispatch, cited, ui_actions


def run_agentic_qa(
    dataset_id: int,
    query: str,
    chat_history: List[Dict[str, str]],
    session: Session,
    model: Optional[str] = None,
    max_iterations: int = MAX_ITERATIONS,
    token_budget: Optional[int] = TOKEN_BUDGET,
    on_event: Optional[Any] = None,
    kiosk_mode: Optional[str] = None,
    displayed_dataset_ids: Optional[List[int]] = None,
    user: Any = None,
) -> Tuple[AgentResult, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[int], str]:
    """Run one agentic Q&A turn. Returns
    (result, citations, topic_refs, ui_actions, highlight_object_ids, model_id).

    `result.answer` has inline `[n]` citation markers and `[[T:n]]` topic
    markers. `citations` maps each `[n]` to {object_id, title} (validated
    against the documents the model retrieved), one representative chunk per
    document. `highlight_object_ids` expands those representatives to EVERY
    chunk of each cited document, so the map lights up whole documents rather
    than a single point (full kiosk mode only — chat-only mode has no map).
    `topic_refs` maps each `[[T:n]]` to {cluster_id, label, object_ids,
    centroid} (validated against the dataset's cluster labels at every
    hierarchy level, so sub-topics are citable too).
    `ui_actions` is the list of declarative view-control directives the model
    emitted."""
    # Use the configured *chat* provider (homescreen setting → env), not the
    # global default, and not the embedding provider. search_documents embeds
    # via the separate embedding client, so chat=Anthropic + embedding=OpenAI
    # is the normal configuration.
    provider = get_chat_client()
    if not provider.supports_tool_use():
        raise NotImplementedError(
            f"Configured chat provider '{provider.provider_name}' does not "
            "support agentic tool use; agentic Q&A requires a tool-capable "
            "chat provider (e.g. Anthropic)."
        )
    resolved_model = model or get_chat_model()

    messages: List[Dict[str, Any]] = []
    for turn in chat_history or []:
        if turn.get("query"):
            messages.append({"role": "user", "content": turn["query"]})
        if turn.get("answer"):
            messages.append({"role": "assistant", "content": turn["answer"]})
    messages.append({"role": "user", "content": query})

    specs, dispatch, cited, ui_actions = build_qa_tools(
        dataset_id, session, kiosk_mode=kiosk_mode,
        displayed_dataset_ids=displayed_dataset_ids,
        user=user,
    )
    result = run_agent_loop(
        provider,
        resolved_model,
        _resolve_system_prompt(kiosk_mode),
        messages,
        specs,
        dispatch,
        max_iterations=max_iterations,
        token_budget=token_budget,
        max_parallel_tools=1,  # SQLAlchemy Session is not thread-safe
        on_event=on_event,
    )

    # Resolve titles for everything the model retrieved, then parse + validate
    # the inline [[id:N]] markers into numbered citations. No dataset filter:
    # `cited` only ever contains ids the tools themselves surfaced, and
    # find_convergence legitimately surfaces items from the auth-checked
    # comparative overlay dataset — their citations must resolve too.
    id_to_title: Dict[int, str] = {}
    id_to_link: Dict[int, Optional[str]] = {}
    if cited:
        # Wire ids at or above the v2 offset are items; the rest are objects.
        v2_docs = _v2_docs(session, dataset_id)
        legacy_ids = [i for i in cited if i < 10**12]
        v2_ids = [i for i in cited if i >= 10**12]
        if legacy_ids:
            rows = (
                session.query(Object.id, Object.title, Object.link)
                .filter(Object.id.in_(legacy_ids))
                .all()
            )
            id_to_title = {r[0]: r[1] for r in rows}
            # A legacy folder dataset's link into the (now private) bucket
            # becomes the app-server path that serves the file (ADR-083).
            id_to_link = {r[0]: normalize_object_link(r[2]) for r in rows}
        if v2_ids and v2_docs is not None:
            titles, links = v2_docs.titles_and_links(v2_ids)
            id_to_title.update(titles)
            id_to_link.update(links)
    result.answer, citations = _format_citations(
        result.answer, cited, id_to_title, id_to_link
    )
    # Fan the per-document citations out to every sister chunk for the map
    # highlight (full mode only; the chat-only mode has no map to highlight, so we
    # skip the extra queries and leave the set per-document).
    cited_ids = [c["object_id"] for c in citations]
    if kiosk_mode == "chat":
        highlight_object_ids = cited_ids
    else:
        highlight_object_ids = _expand_to_document_chunks(
            session, dataset_id, cited_ids
        )
    # Topic markers reference cluster labels, a disjoint marker space from
    # citations, so the two rewrites don't interfere.
    result.answer, topic_refs = _resolve_topic_refs(result.answer, dataset_id, session)
    # Topic-driven highlight, gated on citations: what the map lights up must
    # match what the answer presents, or the client's document-count note
    # contradicts the answer's count.
    #
    # - Answer CITES documents ([n] markers): the citations ARE the enumerated
    #   result set — highlight exactly those (already expanded to every chunk
    #   above). Do NOT union the topic's membership on top: the model may cite
    #   documents beyond the cluster (semantic-search finds) or a verified
    #   SUBSET of the cluster, and unioning made the map count disagree with
    #   the answer (e.g. answer "4 documents", map note "6").
    # - Answer references a topic WITHOUT citations (pure count answers like
    #   "there are 11 documents in X"): highlight the PRIMARY topic's full
    #   membership — the first chip in the answer, the one the count refers
    #   to. Secondary chips mentioned in passing stay clickable to highlight
    #   their clusters on demand.
    #
    # Full mode only; the chat-only mode has no map, so its highlight stays the
    # cited docs.
    if kiosk_mode != "chat" and topic_refs and not citations:
        seen = set(highlight_object_ids)
        for oid in topic_refs[0].get("object_ids") or []:
            if oid not in seen:
                seen.add(oid)
                highlight_object_ids.append(oid)
    return result, citations, topic_refs, ui_actions, highlight_object_ids, resolved_model

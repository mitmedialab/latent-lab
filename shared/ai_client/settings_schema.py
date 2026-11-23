"""Typed schema for per-user / per-call pipeline settings (ADR-056).

Single canonical Pydantic model that's the source of truth for:

  * ``settings`` field on the three upload bodies in
    ``app_server.main`` (Phase A — per-call override).
  * ``/v1/auth/me/settings`` GET/PATCH bodies (Phase B —
    per-user defaults).
  * MCP tool ``inputSchema.properties.settings`` for the three
    upload tools. The MCP submodule vendors a copy at
    ``python/src/latentlab/mcp/settings_schema.py`` to stay
    standalone-installable; the parity test in
    ``tests/test_mcp_settings_schema_parity.py`` asserts the
    two copies stay byte-equivalent.

Adding a new user-overridable setting is a one-line diff to
``PipelineSettings`` (and an immediate diff to the vendored MCP
copy until we factor a shared package). Global-only deploy-config
keys live in ``GLOBAL_ONLY_KEYS`` below and are *not* exposed on
this model — they can only be set via ``PATCH /system-settings``
(admin-only in Phase B).
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


# Keys that may only ever be set in ``system_settings`` (or via env
# at deploy time). Listed here so the per-user / per-call validation
# layer can reject attempts to set them through the user-tier API.
# Not exposed on PipelineSettings — there is no Pydantic field for
# them. The set is here for resolver-side filtering / introspection.
GLOBAL_ONLY_KEYS: frozenset = frozenset({
    "OCR_PARSING",
    "GIT_REPOS_PATH",
    "LIVE_SOURCES_PATH",
    "PROCESSING_SERVER_URL",
    "PUBLIC_BASE_URL",
    "EMBED_FRAME_ANCESTORS",
    "AUTH_SECRET",
    "DB_LOCAL",
    "DB_CONNECTION_NAME",
    "DB_NAME",
    "STORAGE_NAME",
    "OBJECT_STORAGE_TYPE",
    "BOOTSTRAP_ADMIN_EMAIL",
})


class PipelineSettings(BaseModel):
    """Per-user / per-call pipeline settings.

    All fields optional — omitted keys fall through to the next
    tier in the resolution chain (request > dataset > user >
    tenant > system > env, per ADR-056).

    ``extra='forbid'`` means unknown keys raise a 422 on the wire,
    so a typo fails loud rather than silently no-op'ing.

    Secret-flagged fields (provider API keys) are accepted on
    write and redacted to prefix-only on read by the Phase B
    ``GET /v1/auth/me/settings`` handler.
    """

    model_config = {"extra": "forbid"}

    # ---- Processing engine (backend redesign, ADR-069) ------------
    # Opt-in per dataset until Phase 4 migration completes: "v2" routes
    # the dataset through the redesign ingest engine (content-hash diff,
    # per-field chunks + embeddings, job-queue DAG). Default/None =
    # legacy pipeline. v2 datasets have no map visualization until the
    # Phase 3 serving layer lands.
    engine: Optional[Literal["legacy", "v2"]] = None

    # Auto-promote refit layout generations on completion (backend
    # redesign, ADR-072 / spec D26). Off by default: a drift-triggered
    # refit lands as 'ready' and the owner explicitly switches layouts.
    # Headless stream datasets may opt in per dataset.
    auto_promote: Optional[bool] = None

    # ---- Providers ------------------------------------------------
    chat_provider: Optional[
        Literal["openai", "azure-openai", "anthropic", "gemini", "cohere", "ollama"]
    ] = None
    embedding_provider: Optional[
        Literal["openai", "azure-openai", "gemini", "cohere", "ollama", "huggingface"]
    ] = None
    vision_provider: Optional[Literal["openai", "ollama"]] = None
    image_provider: Optional[Literal["openai", "azure-openai"]] = None

    # ---- Models ---------------------------------------------------
    chat_model: Optional[str] = None
    embedding_model: Optional[str] = None
    vision_embedding_model: Optional[str] = None
    vlm_model: Optional[str] = None
    openai_image_model: Optional[str] = None
    azure_openai_image_model: Optional[str] = None

    # ---- Provider API keys (secret=True; redacted on GET) ---------
    openai_api_key: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )
    azure_openai_api_key: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )
    azure_openai_base_url: Optional[str] = None
    azure_openai_api_version: Optional[str] = None
    anthropic_api_key: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )
    gemini_api_key: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )
    cohere_api_key: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )
    huggingface_api_token: Optional[str] = Field(
        default=None, json_schema_extra={"secret": True}
    )

    # ---- Pipeline behavior ----------------------------------------
    topic_mode: Optional[Literal["bottom_up", "top_down"]] = None
    clustering_method: Optional[Literal["kmeans", "hdbscan"]] = None
    # PERCENT of dataset size used as HDBSCAN min_cluster_size (5 = 5%).
    # The computed size is floored at 5 points and capped at 50
    # (clustering.MAX_MIN_CLUSTER_SIZE), so on datasets past ~1,000 items the
    # cap binds, not the percent. The old le=0.5 bound assumed fraction
    # semantics and made the long-standing system default of 5 unexpressible
    # through this schema.
    hdbscan_min_cluster_size_pct: Optional[float] = Field(
        default=None, ge=0.001, le=25.0
    )
    hdbscan_min_samples: Optional[int] = Field(default=None, ge=1, le=1000)
    cluster_selection_method: Optional[Literal["eom", "leaf"]] = None
    topdown_sample_size: Optional[int] = Field(default=None, ge=1, le=100)

    # ---- Image handling -------------------------------------------
    include_images: Optional[bool] = None
    image_embedding_method: Optional[Literal["caption", "vision"]] = None
    context_enriched_captions: Optional[bool] = None
    # How a v2 item's vector weighs an embedded image chunk against its
    # text chunks (ADR-080 §E). "blend" (default): the image counts like
    # one full text chunk in the token-weighted mean. "image_only": the
    # item vector IS the image vector when one was embedded (mnist / emoji
    # maps — the picture is the item); text chunks keep their own vectors
    # for per-field search. Recorded in ItemEmbedding.method.
    image_item_policy: Optional[Literal["blend", "image_only"]] = None

    # ---- HuggingFace ----------------------------------------------
    # Required for 8B+ embedders served via dedicated endpoints.
    huggingface_endpoint_url: Optional[str] = None

    # ---- Multi-method pipeline (UI sends these as lists) ----------
    # The AISettingsModal lets a user pick multiple clustering /
    # topic methods to run in parallel. The singular variants above
    # (`clustering_method`, `topic_mode`) are kept for per-call
    # overrides where the agent picks exactly one.
    clustering_methods: Optional[List[Literal["kmeans", "hdbscan"]]] = None
    topic_methods: Optional[List[Literal["bottom_up", "top_down"]]] = None
    kmeans_k: Optional[str] = None  # "auto" or an integer-as-string
    topdown_hierarchy_depth: Optional[int] = Field(default=None, ge=1, le=10)
    topdown_min_subcluster_size: Optional[int] = Field(default=None, ge=2, le=1000)
    # v2 engine (ADR-072 parity): where the top-down producer clusters —
    # the promoted 2D layout (what the viewer sees; the legacy stage's
    # HDBSCAN-on-UMAP), a mid-dimensional PCA of the item vectors, or
    # "auto" (layout when it is UMAP, else mid-dim).
    topdown_cluster_space: Optional[Literal["auto", "layout", "mid_dim"]] = None
    # v2 engine: the 2D layout method a NEW fit uses. Unset = UMAP where
    # umap-learn is installed (the quality default), else PCA.
    projection_method: Optional[Literal["pca", "umap"]] = None

    # ---- Concept seeding (LLM-pre-labeled clusters) ---------------
    concept_seeding_enabled: Optional[bool] = None
    concept_seeding_count: Optional[int] = Field(default=None, ge=1, le=500)

    # ---- Code chunking (ADR-058) ----------------------------------
    # When "author", git-sourced datasets split each file into one
    # Object per contiguous same-author region of `git blame`. Default
    # "none" keeps the legacy one-Object-per-file behavior.
    code_chunking_method: Optional[Literal["none", "author"]] = None
    # Author runs shorter than this many lines are absorbed into the
    # surrounding majority-author region. Filters out single-line
    # typo fixes from producing meaningless splits.
    code_chunking_min_region_lines: Optional[int] = Field(
        default=None, ge=1, le=10000
    )
    # Pass `-w` to git blame so whitespace-only commits don't hijack
    # attribution. Default behavior is on.
    code_chunking_ignore_whitespace: Optional[bool] = None

    # ---- Article dating from frontmatter (ADR-064) ----------------
    # For folder / live_folder datasets, read each text item's date from
    # its leading YAML frontmatter instead of the file's mtime (which
    # collapses a freshly-extracted historical corpus onto today's date).
    # ON by default: unset / "auto" tries a standard candidate set
    # (date, issue_date, published, …). A specific key (e.g. "issue_date")
    # or comma-separated list overrides the set; "off" (or none/mtime)
    # forces the legacy file-mtime behaviour. Falls back to mtime whenever
    # no frontmatter date is present.
    date_frontmatter_key: Optional[str] = None

    # ---- Live-source ingest filters (ADR-059) ---------------------
    # File-extension exclusion list for live_folder datasets. Composes
    # with the deployment-wide SUPPORTED_EXTENSIONS allowlist at the
    # adapter's is_processable predicate so excluded files never get
    # walked / cloned / blamed / embedded. Applies to all live_folder
    # datasets (not gated on source_type). Normalized on write:
    # lowercased, leading-dot added if missing, whitespace stripped,
    # empties dropped, deduplicated, sorted.
    exclude_extensions: Optional[List[str]] = None

    # ---- Apple Mail source (ADR-082) ------------------------------
    # A hard cap on an Apple Mail dataset: the N most recently changed
    # messages, no backfill. None / 0 = every message (the default: the
    # newest first, older mail admitted in tranches until all are mapped).
    mail_max_messages: Optional[int] = Field(default=None, ge=0, le=2_000_000)
    # Drop the earlier messages a reply quotes below itself ("On … wrote:"
    # and ">" lines) before embedding. None = True.
    mail_strip_quoted: Optional[bool] = None
    # Conversation threads as trajectories (shared/analysis/threads.py):
    # null/true = on, false = every message stays where its own text puts it.
    mail_threads: Optional[bool] = None

    # When True, Google-Drive-sourced datasets export native Google
    # Docs/Sheets/Slides (which have no downloadable bytes) to
    # text/csv and ingest them. When False/None those native files are
    # skipped; regular uploaded files in the folder still ingest.
    gdrive_export_native: Optional[bool] = None

    # ---- Timeline field (ADR-075) ---------------------------------
    # Name of the metadata column the map's timeline slider is mapped
    # to. None / absent = the built-in parsed date (`Object.date`).
    # Persisted only by the dataset OWNER, through
    # `PATCH /dataset/{id}/settings`; whatever the owner ends on is what
    # the dataset opens with for every viewer. Viewers who are not the
    # owner (including anonymous viewers of public datasets) may switch
    # fields for their session only — their choice is never written.
    # The column must classify as a date-like or numeric field
    # (app_server/timeline_field.py); the client mirrors the same
    # heuristic so both sides agree on eligibility.
    timeline_field: Optional[str] = None

    @field_validator("timeline_field", mode="before")
    @classmethod
    def _normalize_timeline_field(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise TypeError(
                "timeline_field must be a string (metadata column name) or null"
            )
        s = v.strip()
        if not s:
            return None  # '' / whitespace = reset to the built-in date
        if len(s) > 255:
            raise ValueError("timeline_field must be at most 255 characters")
        return s

    # ---- Default colouring (ADR-079) ------------------------------
    # The legend's "Color by" field the map opens on for EVERY viewer:
    # "cluster", "group" (the dataset's own grouping column; "Platform"
    # on Algorithmic Mirror) or the name of a metadata column. None /
    # absent = the built-in default, which is "cluster" on every brand
    # but Mirror (whose handoff opens on the platform colouring).
    # Persisted only by the dataset OWNER through
    # `PATCH /dataset/{id}/settings`; whatever the owner ends on is what
    # the dataset opens with for everyone, and any viewer may still
    # switch colourings from the legend for their session only. Like
    # `timeline_field`, the name is NOT checked against the metadata
    # table on write: a column that later disappears falls back to the
    # built-in default at read time.
    default_color_by: Optional[str] = None

    @field_validator("default_color_by", mode="before")
    @classmethod
    def _normalize_default_color_by(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise TypeError(
                "default_color_by must be a string ('cluster', 'group' or a "
                "metadata column name) or null"
            )
        s = v.strip()
        if not s:
            return None  # '' / whitespace = reset to the built-in default
        if len(s) > 255:
            raise ValueError("default_color_by must be at most 255 characters")
        return s

    @field_validator("exclude_extensions", mode="before")
    @classmethod
    def _normalize_exclude_extensions(cls, v):
        if v is None:
            return None
        if not isinstance(v, list):
            raise TypeError("exclude_extensions must be a list")
        seen = set()
        for raw in v:
            if not isinstance(raw, str):
                raise TypeError("exclude_extensions entries must be strings")
            s = raw.strip().lower()
            if not s:
                continue
            if not s.startswith("."):
                s = "." + s
            seen.add(s)
        return sorted(seen)


def secret_keys() -> set:
    """Field names flagged ``secret=True``.

    Used by Phase B's ``GET /v1/auth/me/settings`` handler to know
    which values to redact (return prefix-only) before sending
    settings back over the wire.
    """
    out: set = set()
    for name, field in PipelineSettings.model_fields.items():
        extra = field.json_schema_extra or {}
        if isinstance(extra, dict) and extra.get("secret"):
            out.add(name)
    return out

import os
import time
from typing import Any, Dict, Optional, Tuple

from ..utils.logging import get_logger

logger = get_logger()

# In-memory cache for system settings (admin-managed deployment tier)
_cache: dict = {}
_cache_ts: float = 0.0
_CACHE_TTL: float = 30.0  # seconds

# Per-user settings cache. {user_id: (settings_dict, timestamp)}.
# Same TTL as system_settings — a user changing their own settings via
# PATCH /v1/auth/me/settings invalidates the entry inline so they don't
# wait 30s for their change to take effect on their next upload.
_user_cache: Dict[int, tuple] = {}


def get_system_settings() -> dict:
    """Read system_settings row from DB. Returns the settings dict (may be empty).

    Uses a 30-second TTL cache to avoid hitting the DB on every call.
    Falls back gracefully if the table doesn't exist yet (pre-migration).
    """
    global _cache, _cache_ts

    now = time.time()
    # IMPORTANT: gate the cache on the timestamp, not the dict's truthiness.
    # `if _cache and ...` treats an empty dict as a cache miss, so deployments
    # without a `system_settings` row (e.g. fresh Cloud SQL installs) hit the
    # DB on every call. The hot pipeline path consults this function 5-6×
    # per item, so on a 31k-row dataset the cumulative latency was ~14
    # hours of pure round-trip overhead. `_cache_ts > 0` distinguishes
    # "never populated" from "populated with no settings."
    if _cache_ts > 0 and (now - _cache_ts) < _CACHE_TTL:
        return _cache

    try:
        from ..database import SessionLocal, SystemSettings
        db = SessionLocal()
        try:
            row = db.query(SystemSettings).filter(SystemSettings.id == 1).first()
            stored = (row.settings or {}) if row else {}
            # ADR-057: decrypt secret-flagged fields before caching so
            # consumers see plaintext. Legacy plaintext rows pass
            # through unchanged.
            from shared.auth.crypto import decrypt_secret_fields
            _cache = decrypt_secret_fields(stored)
            _cache_ts = now
        finally:
            db.close()
    except Exception as e:
        # Table may not exist yet (pre-migration) — fall back to empty
        logger.debug(f"Could not read system_settings: {e}")
        _cache = {}
        _cache_ts = now

    return _cache


def invalidate_cache() -> None:
    """Force the next get_system_settings() call to read from DB."""
    global _cache, _cache_ts
    _cache = {}
    _cache_ts = 0.0


# ── Convenience getters (DB first, env var fallback) ──


def detect_default_provider() -> str:
    """Auto-detect the AI provider from environment variables.

    Priority:
    1. Explicit ``AI_PROVIDER`` env var (always wins).
    2. If Azure credentials are fully configured and no ``OPENAI_API_KEY`` → ``azure-openai``.
    3. If ``OPENAI_API_KEY`` is set → ``openai``.
    4. If ``OLLAMA_BASE_URL`` is set and no API keys → ``ollama``.
    5. Fallback: ``openai``.
    """
    explicit = os.getenv("AI_PROVIDER")
    if explicit and explicit.strip():
        return explicit.strip().lower()

    has_openai_key = bool(os.getenv("OPENAI_API_KEY"))
    has_azure_key = bool(os.getenv("AZURE_OPENAI_API_KEY"))
    has_azure_url = bool(os.getenv("AZURE_OPENAI_BASE_URL"))
    has_cohere_key = bool(os.getenv("COHERE_API_KEY"))
    has_hf_token = bool(os.getenv("HUGGINGFACE_API_TOKEN") or os.getenv("HF_TOKEN"))

    if has_azure_key and has_azure_url and not has_openai_key:
        return "azure-openai"
    if has_openai_key:
        return "openai"
    if has_cohere_key and not has_openai_key and not has_azure_key:
        return "cohere"
    if os.getenv("OLLAMA_BASE_URL") and not has_azure_key:
        return "ollama"
    # HuggingFace is embedding-only (no chat) — only select it as default
    # when nothing else is configured. Users who want HF embeddings with a
    # different chat provider should set ``embedding_provider=huggingface``
    # explicitly via system_settings or EMBEDDING_PROVIDER env var.
    if has_hf_token:
        return "huggingface"

    return "openai"


def _env_provider(var: str) -> Optional[str]:
    """Read a role-provider env var, normalized; None if unset/blank."""
    v = os.getenv(var)
    return v.strip().lower() if v and v.strip() else None


# Model-name prefix → candidate provider(s). Used to (a) infer a provider from
# a configured model when none is pinned, and (b) flag provider/model
# mismatches (e.g. a claude-* model on the openai provider). Provider and model
# are coupled in reality; this is the only place that knows the mapping.
_CHAT_MODEL_PROVIDERS = [
    ("claude", ["anthropic"]),
    ("gpt", ["openai", "azure-openai"]),
    ("o1", ["openai", "azure-openai"]),
    ("o3", ["openai", "azure-openai"]),
    ("o4", ["openai", "azure-openai"]),
    ("chatgpt", ["openai", "azure-openai"]),
    ("gemini", ["gemini"]),
    ("command", ["cohere"]),
    ("c4ai", ["cohere"]),
    ("llama", ["ollama"]),
    ("gemma", ["ollama"]),
    ("mistral", ["ollama"]),
    ("qwen", ["ollama"]),
    ("phi", ["ollama"]),
    ("deepseek", ["ollama"]),
]
_EMBED_MODEL_PROVIDERS = [
    ("text-embedding", ["openai", "azure-openai"]),
    ("embed-", ["cohere"]),
    ("gemini-embedding", ["gemini"]),
    ("nomic", ["ollama"]),
]


def _model_provider_candidates(model: str, role: str) -> list:
    """Providers a model could plausibly run on, by name prefix. Empty list =
    unknown/ambiguous model (we don't judge it)."""
    if not model:
        return []
    name = model.strip().lower()
    table = _CHAT_MODEL_PROVIDERS if role == "chat" else _EMBED_MODEL_PROVIDERS
    for prefix, providers in table:
        if name.startswith(prefix):
            return providers
    return []


def _provider_available(provider: str) -> bool:
    """Whether a provider is usable from current config (key / base URL present)."""
    if provider == "ollama":
        return bool(os.getenv("OLLAMA_BASE_URL"))
    if provider == "azure-openai":
        return bool(get_api_key_for_provider("azure-openai")) and bool(
            get_system_settings().get("azure_openai_base_url")
            or os.getenv("AZURE_OPENAI_BASE_URL")
        )
    return bool(get_api_key_for_provider(provider))


def _infer_provider_from_model(model: str, role: str) -> Optional[str]:
    """Infer the provider from a configured model name, but only return one
    whose credentials are present. None if unknown or unavailable."""
    for candidate in _model_provider_candidates(model, role):
        if _provider_available(candidate):
            return candidate
    return None


def get_chat_provider() -> str:
    """Return the chat provider name (e.g. 'openai', 'ollama', 'anthropic').

    Precedence: system_settings (homescreen) → ``CHAT_PROVIDER`` env →
    inferred from the configured chat model (if its key is present) →
    ``AI_PROVIDER`` env / key autodetect. The model-inference step makes
    "just set CHAT_MODEL=claude-… (+ key)" resolve to Anthropic instead of
    silently autodetecting OpenAI. Only fires when no provider is pinned.
    """
    s = get_system_settings()
    pinned = s.get("chat_provider") or _env_provider("CHAT_PROVIDER")
    if pinned:
        return pinned
    return _infer_provider_from_model(get_chat_model(), "chat") or detect_default_provider()


def get_chat_model() -> str:
    """Return the chat model name."""
    s = get_system_settings()
    return s.get("chat_model") or os.getenv("CHAT_MODEL", "")


def _global_embedding_pair(system: Optional[dict] = None) -> Tuple[str, str]:
    """The deployment-tier (provider, model) — what ``get_embedding_provider``
    and ``get_embedding_model_name`` return — resolved over an explicit
    system-settings dict when one is given (so a PATCH can validate what it
    is about to store) and over the live ``system_settings`` row otherwise.
    """
    s = get_system_settings() if system is None else system
    model = s.get("embedding_model") or os.getenv("EMBEDDING_MODEL", "")
    pinned = s.get("embedding_provider") or _env_provider("EMBEDDING_PROVIDER")
    provider = (
        pinned
        or _infer_provider_from_model(model, "embedding")
        or detect_default_provider()
    )
    return provider, model


def get_embedding_provider() -> str:
    """Return the embedding provider name (e.g. 'openai', 'ollama').

    Precedence: system_settings (homescreen) → ``EMBEDDING_PROVIDER`` env →
    inferred from the configured embedding model (if its key is present) →
    ``AI_PROVIDER`` env / key autodetect.
    """
    return _global_embedding_pair()[0]


def provider_model_warnings() -> list:
    """Return human-readable warnings about incompatible provider/model config
    (surfaced in /system-settings so a mismatch is visible before Q&A runs)."""
    warnings = []
    for role, getp, getm, var in (
        ("chat", get_chat_provider, get_chat_model, "CHAT_PROVIDER"),
        ("embedding", get_embedding_provider, get_embedding_model_name, "EMBEDDING_PROVIDER"),
    ):
        provider = getp()
        model = getm()
        candidates = _model_provider_candidates(model, role)
        if model and candidates and provider not in candidates:
            warnings.append(
                f"{role}_model '{model}' is not valid for {role}_provider "
                f"'{provider}' — it expects one of {candidates}. Set {var}="
                f"{candidates[0]} (or the homescreen {role} provider), or pick a "
                f"{provider} model."
                + (
                    " Every dataset created while this stands will fail to embed."
                    if role == "embedding"
                    else ""
                )
            )
        if provider and not _provider_available(provider):
            warnings.append(
                f"{role}_provider '{provider}' has no API key / base URL "
                f"configured."
            )
    return warnings


def get_embedding_model_name() -> str:
    """Return the embedding model name."""
    return _global_embedding_pair()[1]


# ---------------------------------------------------------------------------
# The embedding pair: ONE decision for every door and both engines
# ---------------------------------------------------------------------------


class EmbeddingConfigError(RuntimeError):
    """The configured embedding provider and model cannot work together (or
    are missing). The message is written for the person who can fix it —
    which setting, where — and is surfaced as a 422 at dataset creation,
    as the settings PATCH rejection, and as the job error when a stored
    dataset already carries such a pair."""


def _clean_provider(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip().lower()
    return None


def _clean_model(value: Any) -> Optional[str]:
    # Model names are case-sensitive (HF repos), so only whitespace goes.
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def embedding_pair_problem(provider: Optional[str], model: Optional[str]) -> Optional[str]:
    """None when ``model`` can run on ``provider`` as far as the model-name
    table knows (unknown names pass — custom Ollama tags, HF repos), else
    a one-line reason."""
    if not provider or not model:
        return None
    candidates = _model_provider_candidates(model, "embedding")
    if candidates and provider not in candidates:
        return (
            f"embedding model '{model}' is a {'/'.join(candidates)} model and "
            f"cannot run on the '{provider}' provider"
        )
    return None


def resolve_embedding_space(
    settings: Optional[dict] = None,
    *,
    system: Optional[dict] = None,
    origin: str = "this dataset's settings",
) -> Tuple[str, str]:
    """Decide which (provider, model) a dataset embeds with. Every door and
    both engines go through here, so the same settings always yield the
    same pair.

    ``settings`` is the dataset-level tier — the merged request/user/tenant
    seed at creation, or a stored ``dataset.settings`` later; the
    deployment tier (``system`` when given, else the live system_settings
    row → env → inference → autodetect) fills in what it does not pin.

    Precedence is per PAIR, never per key. A tier that pins both keys
    supplies both. A tier that pins only the model gets the provider
    inferred from the model's name (when that provider's credentials
    exist), else the deployment's provider. A tier that pins only the
    provider takes the deployment's model ONLY when that model belongs to
    the pinned provider — the old key-by-key fallback paired a user's
    ``embedding_provider=cohere`` with the deployment's
    ``text-embedding-3-small`` and every embed call failed. The result is
    validated against the model-name → provider table before anything is
    frozen. Raises EmbeddingConfigError with an actionable message.
    """
    settings = settings or {}
    ds_provider = _clean_provider(settings.get("embedding_provider"))
    ds_model = _clean_model(settings.get("embedding_model"))
    if settings.get("embedding_provided"):
        # A provided-vector source (ADR-053 push streams): the vectors
        # arrive with the items and no provider is ever called, so the
        # pair is a label for the stored vectors — record it, don't judge
        # it. A model name is still required (it is the space's identity).
        provider = ds_provider or _clean_provider(get_embedding_provider())
        model = ds_model or _clean_model(get_embedding_model_name())
        if not provider or not model:
            raise EmbeddingConfigError(
                "a provided-vector source must declare its embedding model "
                "(embedding_model) so its space has an identity."
            )
        return provider, model
    if system is None:
        # Through the public getters so tests (and any deployment-specific
        # patching) that override them still govern the deployment tier.
        sys_provider = _clean_provider(get_embedding_provider())
        sys_model = _clean_model(get_embedding_model_name())
    else:
        raw_provider, raw_model = _global_embedding_pair(system)
        sys_provider, sys_model = _clean_provider(raw_provider), _clean_model(raw_model)

    fix_hint = (
        "Fix the pair in AI Settings (embedding provider + model together), "
        "or via EMBEDDING_PROVIDER / EMBEDDING_MODEL for the deployment default."
    )

    if ds_provider and ds_model:
        provider, model, where = ds_provider, ds_model, origin
    elif ds_model:
        inferred = _infer_provider_from_model(ds_model, "embedding")
        provider = inferred or sys_provider
        model = ds_model
        where = (
            f"{origin} (model) with the provider inferred from its name"
            if inferred
            else f"{origin} (model) with the deployment's provider"
        )
    elif ds_provider:
        provider = ds_provider
        if sys_model and not embedding_pair_problem(ds_provider, sys_model):
            model = sys_model
            where = f"{origin} (provider) with the deployment's model"
        else:
            if sys_model:
                candidates = _model_provider_candidates(sys_model, "embedding")
                because = (
                    f"the deployment's embedding model '{sys_model}' is a "
                    f"{'/'.join(candidates)} model"
                )
            else:
                because = "the deployment has no embedding model configured"
            raise EmbeddingConfigError(
                f"embedding_provider '{ds_provider}' is pinned in {origin} but "
                f"no {ds_provider} embedding model is configured — {because}. "
                f"Pick a {ds_provider} model in AI Settings, or clear the "
                "provider there so the deployment default applies, then try again."
            )
    else:
        provider, model = sys_provider, sys_model
        where = "the deployment settings (AI Settings, EMBEDDING_PROVIDER / EMBEDDING_MODEL)"

    if not provider:
        raise EmbeddingConfigError(
            "no embedding provider is configured — set one in AI Settings or "
            "via EMBEDDING_PROVIDER / AI_PROVIDER."
        )
    if not model:
        raise EmbeddingConfigError(
            f"no embedding model is configured for provider '{provider}' — set "
            "embedding_model in AI Settings or EMBEDDING_MODEL for the deployment."
        )
    problem = embedding_pair_problem(provider, model)
    if problem:
        raise EmbeddingConfigError(f"{problem} (resolved from {where}). {fix_hint}")
    return provider, model


def get_include_images() -> bool:
    """Return whether images should be included in processing."""
    s = get_system_settings()
    val = s.get("include_images")
    if val is not None:
        return bool(val)
    return os.getenv("INCLUDE_IMAGES", "true").lower() in ("true", "1", "yes")


def get_image_embedding_method() -> str:
    """Return 'caption' or 'vision'."""
    s = get_system_settings()
    return s.get("image_embedding_method") or os.getenv("IMAGE_EMBEDDING_METHOD", "caption")


def get_image_item_policy() -> str:
    """Return 'blend' or 'image_only' — how a v2 item's vector weighs an
    embedded image chunk against its text chunks (ADR-080 §E)."""
    s = get_system_settings()
    value = str(s.get("image_item_policy") or os.getenv("IMAGE_ITEM_POLICY", "blend")).lower()
    return value if value in ("blend", "image_only") else "blend"


def get_vlm_model() -> str:
    """Return the VLM model name for image captioning."""
    s = get_system_settings()
    return s.get("vlm_model") or os.getenv("VLM_MODEL", "")


def get_context_enriched_captions() -> bool:
    """Return whether to enrich image captions with document context."""
    s = get_system_settings()
    val = s.get("context_enriched_captions")
    if val is not None:
        return bool(val)
    return os.getenv("CONTEXT_ENRICHED_CAPTIONS", "true").lower() in ("true", "1", "yes")


def get_clustering_methods() -> list:
    """Return list of enabled clustering methods, e.g. ['hdbscan'] or ['hdbscan', 'kmeans']."""
    s = get_system_settings()
    methods = s.get("clustering_methods")
    if methods and isinstance(methods, list):
        return methods
    # Legacy single-value support
    legacy = s.get("clustering_method") or os.getenv("CLUSTERING_METHOD", "hdbscan")
    return [legacy]


def get_topic_methods() -> list:
    """Return list of enabled topic methods, e.g. ['top_down'] or ['top_down', 'bottom_up']."""
    s = get_system_settings()
    methods = s.get("topic_methods")
    if methods and isinstance(methods, list):
        return methods
    # Legacy single-value support
    legacy = s.get("topic_mode") or os.getenv("TOPIC_MODE", "top_down")
    return [legacy]


def get_kmeans_k() -> str:
    """Return 'auto' or an integer string for K-Means k."""
    s = get_system_settings()
    return str(s.get("kmeans_k", "auto"))


def get_concept_seeding_enabled() -> bool:
    """Return whether to auto-propose concepts at dataset upload."""
    s = get_system_settings()
    val = s.get("concept_seeding_enabled")
    if val is not None:
        return bool(val)
    return os.getenv("CONCEPT_SEEDING_ENABLED", "false").lower() in ("true", "1", "yes")


def get_concept_seeding_count() -> int:
    """Return how many concepts to auto-seed (capped at 5)."""
    s = get_system_settings()
    raw = s.get("concept_seeding_count")
    if raw is None:
        raw = os.getenv("CONCEPT_SEEDING_COUNT", "3")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 3
    return max(1, min(5, n))


def get_concept_k_values() -> list:
    """Return the configured k-amplification grid for concept variants.

    Always includes 0.0; non-numeric entries are dropped silently.
    """
    s = get_system_settings()
    raw = s.get("concept_k_values")
    if not raw:
        env = os.getenv("CONCEPT_K_VALUES")
        if env:
            try:
                raw = [float(x.strip()) for x in env.split(",") if x.strip()]
            except ValueError:
                raw = None
    if not raw or not isinstance(raw, list):
        raw = [-1, 0, 2, 5]
    out = []
    for v in raw:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    if 0.0 not in out:
        out.append(0.0)
    return sorted(set(out))


def get_concept_exemplar_count() -> int:
    """Return how many real items to average for direction derivation."""
    s = get_system_settings()
    raw = s.get("concept_exemplar_count")
    if raw is None:
        raw = os.getenv("CONCEPT_EXEMPLAR_COUNT", "30")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 30
    return max(1, n)


def get_pipeline_settings() -> dict:
    """Return all pipeline settings as a dict (for snapshotting into dataset.settings)."""
    return {
        "include_images": get_include_images(),
        "image_embedding_method": get_image_embedding_method(),
        "vlm_model": get_vlm_model(),
        "context_enriched_captions": get_context_enriched_captions(),
        "clustering_methods": get_clustering_methods(),
        "topic_methods": get_topic_methods(),
        "kmeans_k": get_kmeans_k(),
        "hdbscan_min_cluster_size_pct": get_system_settings().get("hdbscan_min_cluster_size_pct", 5),
        "hdbscan_min_samples": get_system_settings().get("hdbscan_min_samples", 5),
        "cluster_selection_method": get_system_settings().get("cluster_selection_method", "eom"),
        "topdown_sample_size": get_system_settings().get("topdown_sample_size", 10),
        "topdown_hierarchy_depth": get_system_settings().get("topdown_hierarchy_depth", "auto"),
        "topdown_min_subcluster_size": get_system_settings().get("topdown_min_subcluster_size", 20),
        # ADR-064: frontmatter-based article dating. Default "auto" (read a
        # date from each text file's YAML frontmatter, fall back to mtime);
        # "off" forces mtime; a specific key/list overrides the auto set.
        "date_frontmatter_key": get_system_settings().get("date_frontmatter_key", "auto"),
        # Latent manipulation / concept projections
        "concept_seeding_enabled": get_concept_seeding_enabled(),
        "concept_seeding_count": get_concept_seeding_count(),
        "concept_k_values": get_concept_k_values(),
        "concept_exemplar_count": get_concept_exemplar_count(),
        # Snapshot the embedding PAIR: the model so concept creation can
        # enforce strict model-match (per spec §"Strict Model-Match
        # Enforcement"), and the provider it runs on — a model without its
        # provider is what let the AI Settings modal show "OpenAI" selected
        # on a Cohere deployment and a legacy dataset record half a pair.
        "embedding_provider": get_embedding_provider(),
        "embedding_model": get_embedding_model_name(),
    }


def validate_pipeline_settings(settings: dict) -> list:
    """Validate pipeline settings and return list of warning/error messages."""
    errors = []
    embed_provider = settings.get("embedding_provider") or get_embedding_provider()
    embed_model = settings.get("embedding_model") or get_embedding_model_name()
    image_method = settings.get("image_embedding_method", "caption")
    include_images = settings.get("include_images", True)

    # Joint-space vision models (CLIP, SigLIP2, Nomic-Vision) live in the
    # registry with their own ``vision_provider`` and embed both text and
    # images themselves — they bypass the text-only-provider warning below.
    is_joint_space_model = False
    try:
        from .embedding_registry import find_joint_space_spec
        is_joint_space_model = find_joint_space_spec(embed_provider, embed_model) is not None
    except Exception:
        pass

    if (
        include_images
        and image_method == "vision"
        and embed_provider in ("openai", "azure-openai", "huggingface")
        and not is_joint_space_model
    ):
        errors.append(
            "Vision embedding is not available with the selected embedding provider "
            "(text-only). Use 'caption' method, or switch the embedding provider to "
            "Cohere, Gemini, Ollama (nomic-embed-vision), or pick a joint-space "
            "vision model (CLIP, SigLIP2)."
        )

    topic_methods = settings.get("topic_methods", [])
    if isinstance(topic_methods, list) and "bottom_up" in topic_methods and "top_down" in topic_methods:
        errors.append("Warning: Running both topic methods increases processing time. For most use cases, Top-Down alone is recommended.")

    clustering_methods = settings.get("clustering_methods")
    if clustering_methods is not None and isinstance(clustering_methods, list) and len(clustering_methods) == 0:
        errors.append("At least one clustering method must be selected.")

    return errors


def get_api_key_for_provider(provider: str) -> Optional[str]:
    """Return the API key for the given provider.

    Checks DB settings first, then falls back to environment variables.
    """
    s = get_system_settings()

    if provider == "openai":
        return s.get("openai_api_key") or os.getenv("OPENAI_API_KEY")
    elif provider == "azure-openai":
        return s.get("azure_openai_api_key") or os.getenv("AZURE_OPENAI_API_KEY")
    elif provider == "anthropic":
        return s.get("anthropic_api_key") or os.getenv("ANTHROPIC_API_KEY")
    elif provider == "gemini":
        # Gemini uses Vertex AI (service account) or API key
        return s.get("gemini_api_key") or os.getenv("GEMINI_API_KEY")
    elif provider == "cohere":
        return s.get("cohere_api_key") or os.getenv("COHERE_API_KEY")
    elif provider == "huggingface":
        return (
            s.get("huggingface_api_token")
            or os.getenv("HUGGINGFACE_API_TOKEN")
            or os.getenv("HF_TOKEN")
        )

    return None


# ---------------------------------------------------------------------------
# Per-user resolution (ADR-056 Phase B)
# ---------------------------------------------------------------------------


def get_user_settings(user) -> dict:
    """Read ``users.settings`` for a given User row.

    Returns a fresh dict (defensive copy) so callers can mutate
    without bleeding into the cache. Secret-flagged fields are
    decrypted on read (ADR-057): the cache stores plaintext so
    repeated hits skip the decrypt cost.

    Cached for ``_CACHE_TTL`` seconds keyed by ``user.id``. The
    cache is invalidated inline by ``invalidate_user_settings`` —
    PATCH /v1/auth/me/settings calls it so the user's own next
    request sees their change immediately rather than after a
    30s wait.

    Always returns a dict — never ``None`` — so callers can
    treat it as iterable without guards.
    """
    if user is None or not getattr(user, "id", None):
        return {}

    now = time.time()
    cached = _user_cache.get(user.id)
    if cached is not None:
        data, ts = cached
        if (now - ts) < _CACHE_TTL:
            return dict(data) if isinstance(data, dict) else {}

    settings = getattr(user, "settings", None)
    if not isinstance(settings, dict):
        settings = {}
    # ADR-057: decrypt secret-flagged fields before caching. Legacy
    # plaintext values pass through `decrypt_secret_fields` unchanged
    # via the `enc::` envelope check in shared/auth/crypto.
    from shared.auth.crypto import decrypt_secret_fields
    plain = decrypt_secret_fields(settings)
    _user_cache[user.id] = (dict(plain), now)
    return dict(plain)


def invalidate_user_settings(user_id: int) -> None:
    """Drop the cached user-settings entry so the next read goes
    back to the DB. Called by PATCH /v1/auth/me/settings."""
    _user_cache.pop(user_id, None)


def get_tenant_settings(user) -> dict:
    """Return ``user.tenant.default_user_settings`` (ADR-056 Phase C).

    Returns an empty dict for self-served users (``tenant_id IS NULL``)
    and for any row where the relationship doesn't resolve. The
    resolver treats the tenant tier as a *default template* — user
    settings always win over tenant; tenant always wins over system.

    Secret-flagged fields are decrypted on read (ADR-057).

    Not cached here because tenant rows change rarely (only via
    ``PATCH /tenants/{slug}/settings``) and the surrounding
    ``get_effective_settings_for_upload`` is itself called once per
    upload, not in a hot loop.
    """
    if user is None or getattr(user, "tenant_id", None) is None:
        return {}
    tenant = getattr(user, "tenant", None)
    if tenant is None:
        return {}
    raw = getattr(tenant, "default_user_settings", None) or {}
    if not isinstance(raw, dict):
        return {}
    from shared.auth.crypto import decrypt_secret_fields
    return decrypt_secret_fields(dict(raw))


def get_effective_settings_for_upload(user) -> dict:
    """Return the merged settings dict to snapshot into
    ``dataset.settings`` on upload (ADR-056 Phase B, extended in
    Phase C with the tenant tier).

    Resolution chain (low → high precedence):

        env defaults → system_settings → tenant.default_user_settings
                     → user.settings

    Plus optional per-call request overrides applied *after* this
    by the upload handler. The schema allowlist is enforced at
    the API boundary; this function just merges.

    Keys listed in ``GLOBAL_ONLY_KEYS`` are dropped from the
    tenant + user tiers defensively — even if a malformed row
    contains them, they can't override the system tier.
    """
    from .settings_schema import GLOBAL_ONLY_KEYS

    system = get_pipeline_settings()
    tenant_tier = get_tenant_settings(user)
    user_tier = get_user_settings(user) if user is not None else {}

    # Drop deploy-config keys from non-system tiers — those are
    # admin-only and must never be overridable per-tenant / per-user.
    tenant_tier = {k: v for k, v in tenant_tier.items() if k not in GLOBAL_ONLY_KEYS}
    user_tier = {k: v for k, v in user_tier.items() if k not in GLOBAL_ONLY_KEYS}

    merged = dict(system)
    merged.update(tenant_tier)
    merged.update(user_tier)
    return merged


def build_dataset_settings_seed(user, request_overrides: dict = None) -> Optional[dict]:
    """Build the initial ``dataset.settings`` value at upload time.

    Returns the merge of ``tenant.default_user_settings``,
    ``user.settings``, and ``request_overrides`` — every tier except
    the system bottom (which the processor's snapshot loop will fill
    at dataset_processor.py:346-352). Final runtime precedence::

        request > user > tenant > system > env

    Each non-system tier is filtered against ``GLOBAL_ONLY_KEYS`` —
    PATCH endpoints reject those keys at the API boundary, but
    defense in depth means a malformed legacy row can't leak
    deploy-config into the snapshot.

    Returns ``None`` if the entire merge is empty so the processor's
    snapshot loop populates dataset.settings purely from system —
    matching pre-Phase-B behaviour for users with no personal config.
    """
    from .settings_schema import GLOBAL_ONLY_KEYS

    def _filter(d: dict) -> dict:
        return {k: v for k, v in (d or {}).items() if k not in GLOBAL_ONLY_KEYS}

    tenant_tier: dict = {}
    user_tier: dict = {}
    if user is not None:
        tenant_tier = _filter(get_tenant_settings(user))
        raw_user = getattr(user, "settings", None) or {}
        if isinstance(raw_user, dict):
            user_tier = _filter(raw_user)

    request_tier = dict(request_overrides or {})
    merged = {**tenant_tier, **user_tier, **request_tier}
    return merged or None


def get_query_time_settings() -> dict:
    """Settings for query-time AI calls (qa-search, summarization,
    any LLM call triggered by reads rather than writes). Always
    resolves to the admin-managed deployment policy:

        env defaults → system_settings

    User-tier settings are intentionally ignored here — see
    ADR-056 §"Query-time resolution". Predictable billing: the
    admin who owns the deployment's system_settings keys pays
    for every query-driven LLM call.
    """
    return get_pipeline_settings()

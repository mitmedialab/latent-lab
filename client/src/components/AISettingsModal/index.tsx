'use client';

import { useEffect, useState } from 'react';
import styles from './AISettingsModal.module.css';
import { BASE_URL } from '@/constants';

interface AISettingsModalProps {
    onClose: () => void;
}

type Provider = 'ollama' | 'openai' | 'azure-openai' | 'anthropic';
type EmbeddingProvider =
    | 'ollama'
    | 'openai'
    | 'azure-openai'
    | 'cohere'
    | 'huggingface';
type ImageEmbeddingMethod = 'caption' | 'vision';

const OPENAI_CHAT_MODELS = ['gpt-4o', 'gpt-4o-mini', 'gpt-4-turbo', 'o3-mini'];
const ANTHROPIC_CHAT_MODELS = ['claude-sonnet-4-6', 'claude-haiku-4-5'];
const OPENAI_EMBEDDING_MODELS = [
    'text-embedding-ada-002',
    'text-embedding-3-small',
    'text-embedding-3-large',
];
const COHERE_EMBEDDING_MODELS = [
    'embed-v4.0',
    'embed-english-v3.0',
    'embed-multilingual-v3.0',
];

// Curated chat-model catalog served by GET /chat-models/catalog. Kept in
// sync with shared/ai_client/model_catalog.py.
interface CatalogEntry {
    id: string;
    display_name: string;
    family: string;
    size: string;
    primary_provider: Provider | string;
    providers: (Provider | string)[];
    ollama_name: string | null;
    openai_name: string | null;
    azure_deployment_hint: string | null;
    hf_reference: string | null;
    description: string;
}

interface CatalogResponse {
    models: CatalogEntry[];
    ollama_available: boolean;
    installed_ollama_tags: string[];
}

// Curated VLM (image captioner) catalog served by GET /vlm-models/catalog.
// Kept in sync with shared/ai_client/vlm_catalog.py.
interface VLMCatalogEntry {
    id: string;
    display_name: string;
    family: string;
    size: string;
    primary_provider: string;
    providers: string[];
    ollama_name: string | null;
    openai_name: string | null;
    hf_reference: string | null;
    description: string;
}

interface VLMCatalogResponse {
    models: VLMCatalogEntry[];
    ollama_available: boolean;
    installed_ollama_tags: string[];
}

/** Embedding model metadata surfaced via GET /embedding-models. */
interface EmbeddingModelSpec {
    id: string;
    display_name: string;
    description: string;
    primary_provider: string;
    fallbacks: string[];
    provider_models: Record<string, string>;
    dimensions: number | null;
    context_length: number | null;
    tags: string[];
    mteb_note: string | null;
    install_hint: string | null;
    supports_multimodal: boolean;
    /** True when text + image embeddings come from the same checkpoint
     *  (CLIP, SigLIP2, Nomic-Vision pair). */
    joint_space?: boolean;
    /** vision_client provider name (e.g. "clip", "siglip2") used when this
     *  joint-space model is selected. */
    vision_provider?: string | null;
}

interface SettingsState {
    chat_provider: Provider;
    chat_model: string;
    embedding_provider: EmbeddingProvider;
    embedding_model: string;
    openai_api_key: string;
    anthropic_api_key: string;
    azure_openai_api_key: string;
    azure_openai_base_url: string;
    azure_openai_api_version: string;
    cohere_api_key: string;
    huggingface_api_token: string;
    huggingface_endpoint_url: string;
    // Pipeline settings
    include_images: boolean;
    image_embedding_method: ImageEmbeddingMethod;
    vlm_model: string;
    context_enriched_captions: boolean;
    clustering_methods: string[];
    topic_methods: string[];
    kmeans_k: string;
    // Advanced HDBSCAN
    hdbscan_min_cluster_size_pct: number;
    hdbscan_min_samples: number;
    cluster_selection_method: string;
    topdown_hierarchy_depth: string;
    topdown_min_subcluster_size: number;
    topdown_sample_size: number;
    // Latent manipulation / concept seeding
    concept_seeding_enabled: boolean;
    concept_seeding_count: number;
    // ADR-078: the engine NEW datasets are created on (deployment tier
    // only — the per-user tier has no such key; its schema forbids it).
    default_engine: 'legacy' | 'v2';
}

const DEFAULT_STATE: SettingsState = {
    chat_provider: 'openai',
    chat_model: '',
    embedding_provider: 'openai',
    embedding_model: '',
    openai_api_key: '',
    anthropic_api_key: '',
    azure_openai_api_key: '',
    azure_openai_base_url: '',
    azure_openai_api_version: '',
    cohere_api_key: '',
    huggingface_api_token: '',
    huggingface_endpoint_url: '',
    include_images: true,
    image_embedding_method: 'vision',
    vlm_model: '',
    context_enriched_captions: true,
    clustering_methods: ['hdbscan'],
    topic_methods: ['top_down'],
    kmeans_k: 'auto',
    hdbscan_min_cluster_size_pct: 5,
    hdbscan_min_samples: 5,
    cluster_selection_method: 'eom',
    topdown_hierarchy_depth: 'auto',
    topdown_min_subcluster_size: 20,
    topdown_sample_size: 10,
    concept_seeding_enabled: false,
    concept_seeding_count: 3,
    default_engine: 'legacy',
};

/** Ensure `current` is in the list; if not, prepend it. */
function ensureInList(options: string[], current: string): string[] {
    if (!current || options.includes(current)) return options;
    return [current, ...options];
}

export default function AISettingsModal({ onClose }: AISettingsModalProps) {
    const [settings, setSettings] = useState<SettingsState>(DEFAULT_STATE);
    const [ollamaChatModels, setOllamaChatModels] = useState<string[]>([]);
    const [ollamaEmbeddingModels, setOllamaEmbeddingModels] = useState<string[]>([]);
    const [catalog, setCatalog] = useState<CatalogResponse | null>(null);
    const [vlmCatalog, setVlmCatalog] = useState<VLMCatalogResponse | null>(null);
    const [pullingModel, setPullingModel] = useState<string | null>(null);
    const [pullMessage, setPullMessage] = useState<string | null>(null);
    const [featuredModels, setFeaturedModels] = useState<EmbeddingModelSpec[]>([]);
    const [availableProviders, setAvailableProviders] = useState<string[]>([]);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [warnings, setWarnings] = useState<string[]>([]);
    const [loading, setLoading] = useState(true);
    const [dirtyFields, setDirtyFields] = useState<Set<string>>(new Set());
    const [showAdvanced, setShowAdvanced] = useState(false);
    // ADR-056 Phase B polish: track inheritance + role for the
    // "X settings inherit from defaults" banner + admin toggle.
    const [inheritedKeys, setInheritedKeys] = useState<string[]>([]);
    const [userRole, setUserRole] = useState<'user' | 'admin'>('user');
    // 'user'  → modal targets /v1/auth/me/settings (personal tier)
    // 'admin' → modal targets /system-settings (deployment defaults).
    // The toggle is rendered only when userRole === 'admin'.
    const [mode, setMode] = useState<'user' | 'admin'>('user');
    // User mode only: "Use deployment default" for the embedding pair.
    // The form can never blank the provider (the buttons only ever pick
    // one), so without this a pinned provider could not be un-pinned
    // from the UI — and the server's "clear the provider in AI Settings"
    // recovery advice would be impossible to follow. Saving sends
    // embedding_provider/embedding_model as null, which deletes both
    // keys from the user tier so the deployment pair applies.
    const [resetEmbeddingPair, setResetEmbeddingPair] = useState(false);

    // Fetch role once on mount so we know whether to render the
    // admin toggle. Errors here are non-fatal — the user just
    // doesn't see the admin path, which is fine for non-admins.
    useEffect(() => {
        (async () => {
            try {
                const res = await fetch(`${BASE_URL}/v1/auth/me`, {
                    credentials: 'include',
                });
                if (res.ok) {
                    const data = await res.json();
                    if (data?.role === 'admin') setUserRole('admin');
                }
            } catch {
                /* non-admin or unauth — treat as user */
            }
        })();
    }, []);

    // Load settings (re-fires when admins toggle modes). ADR-056
    // Phase B: target depends on mode —
    //   mode='user'  → /v1/auth/me/settings (per-user tier; the
    //                  response also tells us which keys are
    //                  inherited from system_settings so we can
    //                  surface that to the user)
    //   mode='admin' → /system-settings (deployment defaults; also
    //                  drives query-time AI calls)
    useEffect(() => {
        (async () => {
            try {
                const url = mode === 'admin'
                    ? `${BASE_URL}/system-settings`
                    : `${BASE_URL}/v1/auth/me/settings`;
                const res = await fetch(url, {
                    credentials: 'include',
                });
                if (res.ok) {
                    const payload = await res.json();
                    // /v1/auth/me/settings wraps the form data inside
                    // effective_settings; /system-settings returns
                    // the form data at the top level.
                    const data = mode === 'admin'
                        ? payload
                        : (payload.effective_settings || {});
                    setInheritedKeys(
                        mode === 'admin'
                            ? []
                            : (payload.inherited_from_system || [])
                    );
                    // Reset dirty tracking on mode switch so we don't
                    // accidentally save a value to the wrong tier.
                    setDirtyFields(new Set());
                    setResetEmbeddingPair(false);
                    // The deployment tier reports an incompatible
                    // provider/model pair (provider_model_warnings) on GET;
                    // show it on open, not only after a save.
                    setWarnings(mode === 'admin' ? payload.warnings || [] : []);
                    setSettings({
                        chat_provider: data.chat_provider || 'openai',
                        chat_model: data.chat_model || '',
                        embedding_provider: data.embedding_provider || 'openai',
                        embedding_model: data.embedding_model || '',
                        openai_api_key: data.openai_api_key || '',
                        anthropic_api_key: data.anthropic_api_key || '',
                        azure_openai_api_key: data.azure_openai_api_key || '',
                        azure_openai_base_url: data.azure_openai_base_url || '',
                        azure_openai_api_version: data.azure_openai_api_version || '',
                        cohere_api_key: data.cohere_api_key || '',
                        huggingface_api_token: data.huggingface_api_token || '',
                        huggingface_endpoint_url: data.huggingface_endpoint_url || '',
                        include_images: data.include_images ?? true,
                        image_embedding_method: data.image_embedding_method || 'vision',
                        vlm_model: data.vlm_model || '',
                        context_enriched_captions: data.context_enriched_captions ?? true,
                        clustering_methods: data.clustering_methods || (data.clustering_method ? [data.clustering_method] : ['hdbscan']),
                        topic_methods: data.topic_methods || (data.topic_mode ? [data.topic_mode] : ['top_down']),
                        kmeans_k: data.kmeans_k ?? 'auto',
                        hdbscan_min_cluster_size_pct: data.hdbscan_min_cluster_size_pct ?? 5,
                        hdbscan_min_samples: data.hdbscan_min_samples ?? 5,
                        cluster_selection_method: data.cluster_selection_method || 'eom',
                        topdown_hierarchy_depth: data.topdown_hierarchy_depth ?? 'auto',
                        topdown_min_subcluster_size: data.topdown_min_subcluster_size ?? 20,
                        topdown_sample_size: data.topdown_sample_size ?? 10,
                        concept_seeding_enabled: data.concept_seeding_enabled ?? false,
                        concept_seeding_count: data.concept_seeding_count ?? 3,
                        default_engine: data.default_engine === 'v2' ? 'v2' : 'legacy',
                    });
                }
            } catch (e) {
                console.error('Failed to load AI settings:', e);
            } finally {
                setLoading(false);
            }
        })();
    }, [mode]);

    // Load the curated embedding-model registry once on mount.
    useEffect(() => {
        (async () => {
            try {
                const res = await fetch(`${BASE_URL}/embedding-models`, {
                    credentials: 'include',
                });
                if (res.ok) {
                    const data = await res.json();
                    setFeaturedModels(data.models || []);
                    setAvailableProviders(data.available_providers || []);
                }
            } catch (e) {
                console.error('Failed to load embedding model registry:', e);
            }
        })();
    }, []);

    // Load Ollama models when a provider is set to ollama
    useEffect(() => {
        if (
            settings.chat_provider === 'ollama' ||
            settings.embedding_provider === 'ollama'
        ) {
            fetchOllamaModels();
        }
    }, [settings.chat_provider, settings.embedding_provider]);

    // Load the curated chat-model catalog on mount. The catalog is the
    // authoritative list of recommended models; it surfaces them in the
    // dropdown even when Ollama hasn't pulled them yet (enabling the
    // "Pull" button).
    useEffect(() => {
        (async () => {
            try {
                const res = await fetch(`${BASE_URL}/chat-models/catalog`, {
                    credentials: 'include',
                });
                if (res.ok) {
                    setCatalog(await res.json());
                }
            } catch (e) {
                console.error('Failed to load chat model catalog:', e);
            }
        })();
    }, []);

    // Load the curated VLM (image captioner) catalog on mount. Same
    // shape as the chat catalog; populates the "VLM Model" dropdown
    // under Images → Caption + Text Embed with recommended LLaVA / Llama
    // Vision / hosted options.
    useEffect(() => {
        (async () => {
            try {
                const res = await fetch(`${BASE_URL}/vlm-models/catalog`, {
                    credentials: 'include',
                });
                if (res.ok) {
                    setVlmCatalog(await res.json());
                }
            } catch (e) {
                console.error('Failed to load VLM catalog:', e);
            }
        })();
    }, []);

    const fetchOllamaModels = async () => {
        try {
            const res = await fetch(`${BASE_URL}/ollama/models`, {
                credentials: 'include',
            });
            if (res.ok) {
                const data = await res.json();
                setOllamaChatModels(data.chat_models || data.models || []);
                setOllamaEmbeddingModels(data.embedding_models || data.models || []);
            }
        } catch (e) {
            console.error('Failed to fetch Ollama models:', e);
        }
    };

    const refreshCatalogInstalled = async () => {
        try {
            const res = await fetch(`${BASE_URL}/chat-models/catalog`, {
                credentials: 'include',
            });
            if (res.ok) setCatalog(await res.json());
        } catch (e) {
            console.error('Failed to refresh catalog:', e);
        }
    };

    const handlePullOllamaModel = async (ollamaTag: string) => {
        setPullingModel(ollamaTag);
        setPullMessage(`Pulling ${ollamaTag}… this may take a few minutes.`);
        setError(null);
        try {
            const res = await fetch(`${BASE_URL}/ollama/pull`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ name: ollamaTag }),
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.detail || `Pull failed (${res.status})`);
            }
            setPullMessage(`Pulled ${ollamaTag}.`);
            await Promise.all([fetchOllamaModels(), refreshCatalogInstalled()]);
            // Auto-select the freshly pulled model if the user clicked its row.
            if (settings.chat_provider === 'ollama') {
                update({ chat_model: ollamaTag });
            }
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Pull failed');
            setPullMessage(null);
        } finally {
            setPullingModel(null);
        }
    };

    const handleSave = async () => {
        setSaving(true);
        setError(null);
        setWarnings([]);
        // A provider without a model is not a usable pair: switching the
        // provider clears the model, and saving that would pin e.g. Cohere
        // while every dataset still embeds with the deployment's model name
        // (the server refuses it too — this just says so before the round
        // trip).
        if (
            !resetEmbeddingPair &&
            (dirtyFields.has('embedding_provider') || dirtyFields.has('embedding_model')) &&
            settings.embedding_provider &&
            !settings.embedding_model
        ) {
            setError(
                `Select an embedding model for ${settings.embedding_provider} before saving — a provider without a model cannot embed anything.`,
            );
            setSaving(false);
            return;
        }
        try {
            const body: Record<string, unknown> = {};
            // Always send pipeline settings when dirty
            const allFields: (keyof SettingsState)[] = [
                'chat_provider', 'chat_model',
                'embedding_provider', 'embedding_model',
                'include_images', 'image_embedding_method', 'vlm_model',
                'context_enriched_captions',
                'clustering_methods', 'topic_methods', 'kmeans_k',
                'hdbscan_min_cluster_size_pct', 'hdbscan_min_samples',
                'cluster_selection_method',
                'topdown_sample_size', 'topdown_hierarchy_depth',
                'topdown_min_subcluster_size',
                'concept_seeding_enabled', 'concept_seeding_count',
            ];
            for (const key of allFields) {
                if (dirtyFields.has(key)) {
                    body[key] = settings[key];
                }
            }
            // Deployment tier only: PATCH /v1/auth/me/settings validates
            // against PipelineSettings (extra='forbid'), which has no
            // default_engine key, so the user tier must never send it.
            if (mode === 'admin' && dirtyFields.has('default_engine')) {
                body.default_engine = settings.default_engine;
            }
            if (resetEmbeddingPair && mode === 'user') {
                // null deletes the key from the user tier (see the PATCH
                // docs) — both keys together, so the pair is inherited
                // whole and never half-pinned.
                body.embedding_provider = null;
                body.embedding_model = null;
            }

            // API keys handling
            if (
                dirtyFields.has('openai_api_key') &&
                settings.openai_api_key &&
                !settings.openai_api_key.startsWith('...')
            ) {
                body.openai_api_key = settings.openai_api_key;
            }
            if (
                dirtyFields.has('anthropic_api_key') &&
                settings.anthropic_api_key &&
                !settings.anthropic_api_key.startsWith('...')
            ) {
                body.anthropic_api_key = settings.anthropic_api_key;
            }
            if (
                dirtyFields.has('azure_openai_api_key') &&
                settings.azure_openai_api_key &&
                !settings.azure_openai_api_key.startsWith('...')
            ) {
                body.azure_openai_api_key = settings.azure_openai_api_key;
            }
            if (dirtyFields.has('azure_openai_base_url')) {
                body.azure_openai_base_url = settings.azure_openai_base_url;
            }
            if (dirtyFields.has('azure_openai_api_version')) {
                body.azure_openai_api_version = settings.azure_openai_api_version;
            }
            if (
                dirtyFields.has('cohere_api_key') &&
                settings.cohere_api_key &&
                !settings.cohere_api_key.startsWith('...')
            ) {
                body.cohere_api_key = settings.cohere_api_key;
            }
            if (
                dirtyFields.has('huggingface_api_token') &&
                settings.huggingface_api_token &&
                !settings.huggingface_api_token.startsWith('...')
            ) {
                body.huggingface_api_token = settings.huggingface_api_token;
            }
            if (dirtyFields.has('huggingface_endpoint_url')) {
                body.huggingface_endpoint_url = settings.huggingface_endpoint_url;
            }

            if (Object.keys(body).length === 0) {
                onClose();
                return;
            }

            // ADR-056 Phase B: target depends on mode. Both endpoints
            // accept the same field shape (PipelineSettings); only
            // the persistence tier differs. Setting a key to null on
            // /v1/auth/me/settings removes it from user.settings so
            // the value falls through to system defaults.
            const saveUrl = mode === 'admin'
                ? `${BASE_URL}/system-settings`
                : `${BASE_URL}/v1/auth/me/settings`;
            const res = await fetch(saveUrl, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify(body),
            });

            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.detail || 'Failed to save settings');
            }

            const data = await res.json();
            if (data.warnings && data.warnings.length > 0) {
                setWarnings(data.warnings);
                // Show warnings briefly then close
                setTimeout(() => onClose(), 2000);
            } else {
                onClose();
            }
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Failed to save');
        } finally {
            setSaving(false);
        }
    };

    const update = (partial: Partial<SettingsState>) => {
        setDirtyFields((prev) => {
            const next = new Set(prev);
            for (const key of Object.keys(partial)) {
                next.add(key);
            }
            return next;
        });
        setSettings((prev) => ({ ...prev, ...partial }));
    };

    const toggleArrayItem = (field: 'clustering_methods' | 'topic_methods', item: string) => {
        const current = settings[field];
        const next = current.includes(item)
            ? current.filter((i) => i !== item)
            : [...current, item];
        // Ensure at least one clustering method
        if (field === 'clustering_methods' && next.length === 0) return;
        update({ [field]: next } as Partial<SettingsState>);
    };

    const needsOpenAIKey =
        settings.chat_provider === 'openai' ||
        settings.embedding_provider === 'openai';
    const needsAnthropicKey = settings.chat_provider === 'anthropic';
    const needsAzureConfig =
        settings.chat_provider === 'azure-openai' ||
        settings.embedding_provider === 'azure-openai';
    const needsCohereKey = settings.embedding_provider === 'cohere';
    const needsHuggingFaceKey = settings.embedding_provider === 'huggingface';

    // OpenAI and Azure OpenAI lack image-capable embedding models. HuggingFace
    // is text-only by default but exposes joint-space CLIP/SigLIP2 models —
    // when one of those is selected, vision is allowed. Ollama (paired
    // nomic-embed-text + nomic-embed-vision) and Cohere (embed-v4.0 joint
    // text/image space) support vision natively.
    const isJointSpaceVisionModel =
        settings.embedding_provider === 'huggingface' &&
        featuredModels.some(
            (m) =>
                (m as EmbeddingModelSpec & { joint_space?: boolean }).joint_space === true &&
                m.provider_models[settings.embedding_provider] === settings.embedding_model,
        );
    const visionBlocked =
        settings.embedding_provider === 'openai' ||
        settings.embedding_provider === 'azure-openai' ||
        (settings.embedding_provider === 'huggingface' && !isJointSpaceVisionModel);
    const showImageSettings = settings.include_images;
    const showCaptionSettings = showImageSettings && settings.image_embedding_method === 'caption';
    const showKmeansK = settings.clustering_methods.includes('kmeans');
    const showBothTopicWarning =
        settings.topic_methods.includes('top_down') &&
        settings.topic_methods.includes('bottom_up');

    const catalogOllamaTags = (catalog?.models ?? [])
        .map((m) => m.ollama_name)
        .filter((t): t is string => !!t);
    const catalogOpenAINames = (catalog?.models ?? [])
        .map((m) => m.openai_name)
        .filter((t): t is string => !!t);

    /** Merge two lists, preserving order from `primary` then `extra`, de-duped. */
    const mergeUnique = (primary: string[], extra: string[]): string[] => {
        const seen = new Set<string>();
        const out: string[] = [];
        for (const x of [...primary, ...extra]) {
            if (!x || seen.has(x)) continue;
            seen.add(x);
            out.push(x);
        }
        return out;
    };

    const getChatModelOptions = (): string[] => {
        let options: string[];
        switch (settings.chat_provider) {
            case 'ollama':
                // Show every catalog Ollama model first (recommended), even
                // if it's not yet installed. That way the user can pick one
                // and hit "Pull" inline. Append whatever extra tags the local
                // Ollama server reports.
                options = mergeUnique(catalogOllamaTags, ollamaChatModels);
                break;
            case 'openai':
            case 'azure-openai':
                options = mergeUnique(catalogOpenAINames, OPENAI_CHAT_MODELS);
                break;
            case 'anthropic':
                options = ANTHROPIC_CHAT_MODELS;
                break;
            default:
                options = [];
        }
        return ensureInList(options, settings.chat_model);
    };

    const installedOllamaTags = new Set(
        catalog?.installed_ollama_tags ?? ollamaChatModels,
    );
    const currentOllamaTagMissing =
        settings.chat_provider === 'ollama' &&
        !!settings.chat_model &&
        !installedOllamaTags.has(settings.chat_model) &&
        catalogOllamaTags.includes(settings.chat_model);

    const getEmbeddingModelOptions = (): string[] => {
        // Prefer the curated registry when it provides a mapping for the
        // current provider — that way "MTEB clustering leader" and friends
        // show up even if the user hasn't typed the exact HF repo id.
        const registryOptions = featuredModels
            .map((m) => m.provider_models[settings.embedding_provider])
            .filter((s): s is string => Boolean(s));

        let defaultOptions: string[];
        switch (settings.embedding_provider) {
            case 'ollama':
                defaultOptions = ollamaEmbeddingModels;
                break;
            case 'openai':
            case 'azure-openai':
                defaultOptions = OPENAI_EMBEDDING_MODELS;
                break;
            case 'cohere':
                defaultOptions = COHERE_EMBEDDING_MODELS;
                break;
            case 'huggingface':
                defaultOptions = [];
                break;
            default:
                defaultOptions = [];
        }
        // Registry entries first (in curated order), then provider-specific
        // fallbacks that aren't already in the registry, then the user's
        // current value so it round-trips cleanly.
        const merged = [
            ...registryOptions,
            ...defaultOptions.filter((m) => !registryOptions.includes(m)),
        ];
        return ensureInList(merged, settings.embedding_model);
    };

    /** The registry entry (if any) that matches the current embedding_model. */
    const currentModelSpec = featuredModels.find(
        (m) =>
            m.provider_models[settings.embedding_provider] ===
                settings.embedding_model,
    );

    if (loading) {
        return (
            <div className={styles.backdrop} onClick={onClose}>
                <div className={styles.modal} onClick={(e) => e.stopPropagation()}>
                    <p>Loading...</p>
                </div>
            </div>
        );
    }

    return (
        <div className={styles.backdrop} onClick={onClose}>
            <div className={styles.modal} onClick={(e) => e.stopPropagation()}>
                <h2 className={styles.title}>
                    AI Settings
                    {mode === 'admin' && (
                        <span style={{ marginLeft: '0.5em', fontSize: '0.7em', fontWeight: 'normal', color: '#b45309' }}>
                            — Deployment defaults (admin)
                        </span>
                    )}
                </h2>

                {/* ADR-056 Phase B: tier banner. Tells the user which
                    settings tier they're editing and (for admins) lets
                    them flip to the other tier in one click. */}
                {mode === 'user' ? (
                    <div
                        style={{
                            background: '#f3f4f6',
                            border: '1px solid #d1d5db',
                            borderRadius: 6,
                            padding: '10px 14px',
                            marginBottom: 16,
                            fontSize: '0.875rem',
                            color: '#374151',
                        }}
                    >
                        <div>
                            <strong>Your settings.</strong> Changes here apply to
                            your future uploads only. Query-time AI (semantic
                            search, summarization) uses the deployment defaults
                            set by an admin.
                        </div>
                        {inheritedKeys.length > 0 && (
                            <div style={{ marginTop: 6, color: '#6b7280' }}>
                                {inheritedKeys.length}{' '}
                                {inheritedKeys.length === 1 ? 'setting is' : 'settings are'}{' '}
                                inheriting from deployment defaults.
                            </div>
                        )}
                        {userRole === 'admin' && (
                            <button
                                type="button"
                                onClick={() => setMode('admin')}
                                style={{
                                    marginTop: 8,
                                    background: 'transparent',
                                    border: '1px solid #6b7280',
                                    color: '#374151',
                                    padding: '4px 10px',
                                    borderRadius: 4,
                                    fontSize: '0.8125rem',
                                    cursor: 'pointer',
                                }}
                            >
                                Edit deployment defaults →
                            </button>
                        )}
                    </div>
                ) : (
                    <div
                        style={{
                            background: '#fef3c7',
                            border: '1px solid #f59e0b',
                            borderRadius: 6,
                            padding: '10px 14px',
                            marginBottom: 16,
                            fontSize: '0.875rem',
                            color: '#78350f',
                        }}
                    >
                        <div>
                            <strong>⚠ Deployment defaults.</strong> Changes here
                            affect <em>every user</em> on this deployment and
                            drive query-time AI calls. Your personal preferences
                            live in the user settings panel.
                        </div>
                        <button
                            type="button"
                            onClick={() => setMode('user')}
                            style={{
                                marginTop: 8,
                                background: 'transparent',
                                border: '1px solid #78350f',
                                color: '#78350f',
                                padding: '4px 10px',
                                borderRadius: 4,
                                fontSize: '0.8125rem',
                                cursor: 'pointer',
                            }}
                        >
                            ← Back to your settings
                        </button>
                    </div>
                )}

                {/* Chat Model Section */}
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Chat Model</div>
                    <div className={styles.providerRow}>
                        {(['ollama', 'openai', 'azure-openai', 'anthropic'] as Provider[]).map(
                            (p) => (
                                <button
                                    key={p}
                                    className={`${styles.providerBtn} ${settings.chat_provider === p ? styles.providerBtnActive : ''}`}
                                    onClick={() =>
                                        update({ chat_provider: p, chat_model: '' })
                                    }
                                >
                                    {p === 'ollama'
                                        ? 'Local (Ollama)'
                                        : p === 'openai'
                                          ? 'OpenAI'
                                          : p === 'azure-openai'
                                            ? 'Azure OpenAI'
                                            : 'Anthropic'}
                                </button>
                            ),
                        )}
                    </div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>Model</label>
                        <select
                            className={styles.select}
                            value={settings.chat_model}
                            onChange={(e) =>
                                update({ chat_model: e.target.value })
                            }
                        >
                            <option value="">
                                {getChatModelOptions().length === 0
                                    ? 'No models available'
                                    : 'Select a model...'}
                            </option>
                            {getChatModelOptions().map((m) => {
                                const notInstalled =
                                    settings.chat_provider === 'ollama' &&
                                    catalogOllamaTags.includes(m) &&
                                    !installedOllamaTags.has(m);
                                return (
                                    <option key={m} value={m}>
                                        {m}
                                        {notInstalled ? ' (not installed — click Pull below)' : ''}
                                    </option>
                                );
                            })}
                        </select>
                    </div>
                    {currentOllamaTagMissing && (
                        <div className={styles.fieldRow}>
                            <span className={styles.fieldHint}>
                                {settings.chat_model} is not installed on the
                                local Ollama server yet.
                            </span>
                            <button
                                className={styles.providerBtn}
                                onClick={() => handlePullOllamaModel(settings.chat_model)}
                                disabled={pullingModel === settings.chat_model}
                            >
                                {pullingModel === settings.chat_model
                                    ? 'Pulling…'
                                    : `Pull ${settings.chat_model}`}
                            </button>
                        </div>
                    )}
                    {settings.chat_provider === 'ollama' && catalog && !catalog.ollama_available && (
                        <span className={styles.fieldHint}>
                            Ollama is not reachable at the configured
                            OLLAMA_BASE_URL. Pulling models requires a running
                            Ollama server.
                        </span>
                    )}
                    {pullMessage && (
                        <span className={styles.fieldHint}>{pullMessage}</span>
                    )}
                </div>

                <hr className={styles.divider} />

                {/* Embedding Model Section */}
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Embedding Model</div>
                    <div className={styles.providerRow}>
                        {(['ollama', 'openai', 'azure-openai', 'cohere', 'huggingface'] as EmbeddingProvider[]).map(
                            (p) => (
                                <button
                                    key={p}
                                    className={`${styles.providerBtn} ${settings.embedding_provider === p ? styles.providerBtnActive : ''}`}
                                    onClick={() => {
                                        setResetEmbeddingPair(false);
                                        update({
                                            embedding_provider: p,
                                            embedding_model: '',
                                            // Reset vision to caption when switching
                                            // to a text-only embedder.
                                            ...((p === 'openai' ||
                                                p === 'azure-openai' ||
                                                p === 'huggingface') &&
                                            settings.image_embedding_method === 'vision'
                                                ? { image_embedding_method: 'caption' as ImageEmbeddingMethod }
                                                : {}),
                                        });
                                    }}
                                >
                                    {p === 'ollama'
                                        ? 'Local (Ollama)'
                                        : p === 'openai'
                                          ? 'OpenAI'
                                          : p === 'azure-openai'
                                            ? 'Azure OpenAI'
                                            : p === 'cohere'
                                              ? 'Cohere'
                                              : 'HuggingFace'}
                                </button>
                            ),
                        )}
                    </div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>Model</label>
                        <select
                            className={styles.select}
                            value={settings.embedding_model}
                            onChange={(e) => {
                                setResetEmbeddingPair(false);
                                update({ embedding_model: e.target.value });
                            }}
                        >
                            <option value="">
                                {getEmbeddingModelOptions().length === 0
                                    ? 'No models available'
                                    : 'Select a model...'}
                            </option>
                            {getEmbeddingModelOptions().map((m) => {
                                const spec = featuredModels.find(
                                    (s) =>
                                        s.provider_models[settings.embedding_provider] === m,
                                );
                                return (
                                    <option key={m} value={m}>
                                        {spec ? `${spec.display_name} — ${m}` : m}
                                    </option>
                                );
                            })}
                        </select>
                    </div>
                    {currentModelSpec && (
                        <div className={styles.fieldRow}>
                            <span className={styles.fieldHint}>
                                {currentModelSpec.description}
                                {currentModelSpec.dimensions
                                    ? ` · ${currentModelSpec.dimensions}-dim`
                                    : ''}
                                {currentModelSpec.mteb_note
                                    ? ` · ${currentModelSpec.mteb_note}`
                                    : ''}
                                {currentModelSpec.install_hint
                                    ? ` · ${currentModelSpec.install_hint}`
                                    : ''}
                            </span>
                        </div>
                    )}
                    {settings.embedding_provider === 'huggingface' && (
                        <div className={styles.fieldRow}>
                            <span className={styles.fieldHint}>
                                Large MTEB-leader models (F2LLM 14B, Qwen3-8B, Octen-8B)
                                aren&apos;t available on the free serverless tier — set
                                <code> HUGGINGFACE_ENDPOINT_URL </code>
                                to a dedicated Inference Endpoint for those models.
                            </span>
                        </div>
                    )}
                    {availableProviders.length > 0 &&
                        !availableProviders.includes(settings.embedding_provider) && (
                            <div className={styles.fieldRow}>
                                <span className={styles.warning}>
                                    No credentials detected for this provider. Add the
                                    matching API key below before saving.
                                </span>
                            </div>
                        )}
                    {mode === 'user' &&
                        (resetEmbeddingPair ||
                            !inheritedKeys.includes('embedding_provider') ||
                            !inheritedKeys.includes('embedding_model')) && (
                            <div className={styles.fieldRow}>
                                {resetEmbeddingPair ? (
                                    <span className={styles.fieldHint}>
                                        Your embedding provider and model will follow the
                                        deployment default once you save.
                                    </span>
                                ) : (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            setResetEmbeddingPair(true);
                                            setDirtyFields((prev) => {
                                                const next = new Set(prev);
                                                next.delete('embedding_provider');
                                                next.delete('embedding_model');
                                                return next;
                                            });
                                        }}
                                        style={{
                                            background: 'transparent',
                                            border: '1px solid #6b7280',
                                            color: '#374151',
                                            padding: '4px 10px',
                                            borderRadius: 4,
                                            fontSize: '0.8125rem',
                                            cursor: 'pointer',
                                        }}
                                        title="Remove your personal embedding provider/model so new datasets use the deployment's pair"
                                    >
                                        Use deployment default
                                    </button>
                                )}
                            </div>
                        )}
                </div>

                <hr className={styles.divider} />

                {/* Images Section */}
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Images</div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>Include Images</label>
                        <div className={styles.providerRow}>
                            {[true, false].map((val) => (
                                <button
                                    key={String(val)}
                                    className={`${styles.providerBtn} ${settings.include_images === val ? styles.providerBtnActive : ''}`}
                                    onClick={() => update({ include_images: val })}
                                >
                                    {val ? 'Yes' : 'No'}
                                </button>
                            ))}
                        </div>
                    </div>

                    {showImageSettings && (
                        <>
                            <div className={styles.fieldRow}>
                                <label className={styles.fieldLabel}>Image Embedding Method</label>
                                <div className={styles.providerRow}>
                                    <button
                                        className={`${styles.providerBtn} ${settings.image_embedding_method === 'caption' ? styles.providerBtnActive : ''}`}
                                        onClick={() => update({ image_embedding_method: 'caption' })}
                                    >
                                        Caption + Text Embed
                                    </button>
                                    <button
                                        className={`${styles.providerBtn} ${settings.image_embedding_method === 'vision' ? styles.providerBtnActive : ''} ${visionBlocked ? styles.providerBtnDisabled : ''}`}
                                        onClick={() => {
                                            if (!visionBlocked) {
                                                update({ image_embedding_method: 'vision' });
                                            }
                                        }}
                                        title={visionBlocked ? 'Not available with OpenAI/Azure OpenAI embeddings' : ''}
                                    >
                                        Vision Model Embed
                                    </button>
                                </div>
                                {visionBlocked && settings.image_embedding_method !== 'vision' && (
                                    <span className={styles.fieldHint}>
                                        Vision embedding requires Local (Ollama) with a paired model, or a hosted joint text/image embedder (Cohere embed-v4.0).
                                    </span>
                                )}
                            </div>

                            {showImageSettings && settings.image_embedding_method === 'vision' && (
                                <div className={styles.fieldRow}>
                                    <label className={styles.fieldLabel}>Vision Embedding Model</label>
                                    <input
                                        className={styles.select}
                                        value={
                                            settings.embedding_provider === 'cohere'
                                                ? (settings.embedding_model || 'embed-v4.0')
                                                : 'nomic-embed-vision-v1.5'
                                        }
                                        readOnly
                                        style={{ opacity: 0.7, cursor: 'default' }}
                                    />
                                    {settings.embedding_provider === 'cohere' && (
                                        <span className={styles.fieldHint}>
                                            Cohere embed-v4.0 encodes text and images into a shared vector space.
                                        </span>
                                    )}
                                </div>
                            )}

                            {showCaptionSettings && (
                                <>
                                    {(() => {
                                        // Build the VLM dropdown from three sources:
                                        // 1. The curated VLM catalog (recommended LLaVA/Llama Vision/GPT-4o mini)
                                        // 2. Any vision-capable model the local Ollama server already reports
                                        // 3. The user's currently-selected value (so it round-trips)
                                        const vlmCatalogTags = (vlmCatalog?.models ?? [])
                                            .map((v) => v.ollama_name)
                                            .filter((s): s is string => !!s);
                                        const localVisionTags = ollamaChatModels.filter(
                                            (m) =>
                                                m.toLowerCase().includes('vision') ||
                                                m.toLowerCase().includes('llava'),
                                        );
                                        const vlmOptions = mergeUnique(
                                            vlmCatalogTags,
                                            localVisionTags,
                                        );
                                        const installedVlmTags = new Set(
                                            vlmCatalog?.installed_ollama_tags ?? [],
                                        );
                                        const currentVlmSpec = (vlmCatalog?.models ?? []).find(
                                            (v) => v.ollama_name === settings.vlm_model,
                                        );
                                        return (
                                            <>
                                                <div className={styles.fieldRow}>
                                                    <label className={styles.fieldLabel}>VLM Model (Image Captioning)</label>
                                                    <select
                                                        className={styles.select}
                                                        value={settings.vlm_model}
                                                        onChange={(e) => update({ vlm_model: e.target.value })}
                                                    >
                                                        <option value="">Default VLM</option>
                                                        {ensureInList(vlmOptions, settings.vlm_model).map((m) => {
                                                            const spec = (vlmCatalog?.models ?? []).find(
                                                                (v) => v.ollama_name === m,
                                                            );
                                                            const notInstalled =
                                                                vlmCatalogTags.includes(m) &&
                                                                !installedVlmTags.has(m);
                                                            const label = spec
                                                                ? `${spec.display_name} — ${m}`
                                                                : m;
                                                            return (
                                                                <option key={m} value={m}>
                                                                    {label}
                                                                    {notInstalled ? ' (not installed)' : ''}
                                                                </option>
                                                            );
                                                        })}
                                                    </select>
                                                </div>
                                                {currentVlmSpec && (
                                                    <div className={styles.fieldRow}>
                                                        <span className={styles.fieldHint}>
                                                            {currentVlmSpec.description}
                                                        </span>
                                                    </div>
                                                )}
                                                {currentVlmSpec?.ollama_name &&
                                                    !installedVlmTags.has(currentVlmSpec.ollama_name) && (
                                                        <div className={styles.fieldRow}>
                                                            <button
                                                                className={styles.providerBtn}
                                                                onClick={() =>
                                                                    handlePullOllamaModel(currentVlmSpec.ollama_name as string)
                                                                }
                                                                disabled={pullingModel === currentVlmSpec.ollama_name}
                                                            >
                                                                {pullingModel === currentVlmSpec.ollama_name
                                                                    ? 'Pulling…'
                                                                    : `Pull ${currentVlmSpec.ollama_name}`}
                                                            </button>
                                                        </div>
                                                    )}
                                            </>
                                        );
                                    })()}
                                    <div className={styles.checkboxRow}>
                                        <label className={styles.checkboxLabel}>
                                            <input
                                                type="checkbox"
                                                checked={settings.context_enriched_captions}
                                                onChange={(e) => update({ context_enriched_captions: e.target.checked })}
                                            />
                                            Context-Enriched Captions
                                        </label>
                                        <span className={styles.fieldHint}>
                                            Enrich image captions with document context before embedding
                                        </span>
                                    </div>
                                </>
                            )}
                        </>
                    )}
                </div>

                <hr className={styles.divider} />

                {/* Clustering Section */}
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Clustering</div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>Methods</label>
                        <div className={styles.checkboxGroup}>
                            <label className={styles.checkboxLabel}>
                                <input
                                    type="checkbox"
                                    checked={settings.clustering_methods.includes('hdbscan')}
                                    onChange={() => toggleArrayItem('clustering_methods', 'hdbscan')}
                                />
                                HDBSCAN
                            </label>
                            <label className={styles.checkboxLabel}>
                                <input
                                    type="checkbox"
                                    checked={settings.clustering_methods.includes('kmeans')}
                                    onChange={() => toggleArrayItem('clustering_methods', 'kmeans')}
                                />
                                K-Means
                            </label>
                        </div>
                        <span className={styles.fieldHint}>
                            {settings.clustering_methods.includes('hdbscan') && !settings.clustering_methods.includes('kmeans')
                                ? 'Auto cluster count, density-based, hierarchical sub-clustering'
                                : settings.clustering_methods.includes('kmeans') && !settings.clustering_methods.includes('hdbscan')
                                  ? 'Fixed cluster count (via silhouette score or manual), single level'
                                  : 'Both methods will run; use the visualization toggle to switch views'}
                        </span>
                    </div>

                    {showKmeansK && (
                        <div className={styles.fieldRow}>
                            <label className={styles.fieldLabel}>K-Means k</label>
                            <select
                                className={styles.select}
                                value={settings.kmeans_k}
                                onChange={(e) => update({ kmeans_k: e.target.value })}
                            >
                                <option value="auto">Auto (silhouette score)</option>
                                {[2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20].map((k) => (
                                    <option key={k} value={String(k)}>{k}</option>
                                ))}
                            </select>
                        </div>
                    )}
                </div>

                <hr className={styles.divider} />

                {/* Topic Labeling Section */}
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Topic Labeling</div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>Methods</label>
                        <div className={styles.checkboxGroup}>
                            <label className={styles.checkboxLabel}>
                                <input
                                    type="checkbox"
                                    checked={settings.topic_methods.includes('top_down')}
                                    onChange={() => toggleArrayItem('topic_methods', 'top_down')}
                                />
                                Top-Down
                            </label>
                            <label className={styles.checkboxLabel}>
                                <input
                                    type="checkbox"
                                    checked={settings.topic_methods.includes('bottom_up')}
                                    onChange={() => toggleArrayItem('topic_methods', 'bottom_up')}
                                />
                                Bottom-Up
                            </label>
                        </div>
                        {showBothTopicWarning && (
                            <span className={styles.warning}>
                                Running both methods increases processing time. For most use cases, Top-Down alone is recommended.
                            </span>
                        )}
                        <span className={styles.fieldHint}>
                            {settings.topic_methods.includes('top_down') && !settings.topic_methods.includes('bottom_up')
                                ? 'Cluster first, then label clusters with LLM (fast, hierarchical)'
                                : settings.topic_methods.includes('bottom_up') && !settings.topic_methods.includes('top_down')
                                  ? 'Per-item LLM topic extraction (detailed, independent of clusters)'
                                  : 'Top-Down labels clusters; Bottom-Up extracts per-item topics as an overlay'}
                        </span>
                    </div>
                </div>

                {/* Advanced Section (collapsible) */}
                <div className={styles.section}>
                    <button
                        className={styles.advancedToggle}
                        onClick={() => setShowAdvanced(!showAdvanced)}
                    >
                        {showAdvanced ? '- Advanced' : '+ Advanced'}
                    </button>

                    {showAdvanced && (
                        <div className={styles.advancedContent}>
                            {settings.clustering_methods.includes('hdbscan') && (
                                <>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>HDBSCAN Min Cluster Size %</label>
                                        <input
                                            className={styles.input}
                                            type="number"
                                            min={1}
                                            max={50}
                                            value={settings.hdbscan_min_cluster_size_pct}
                                            onChange={(e) => update({ hdbscan_min_cluster_size_pct: parseInt(e.target.value) || 5 })}
                                        />
                                    </div>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>HDBSCAN Min Samples</label>
                                        <input
                                            className={styles.input}
                                            type="number"
                                            min={1}
                                            max={100}
                                            value={settings.hdbscan_min_samples}
                                            onChange={(e) => update({ hdbscan_min_samples: parseInt(e.target.value) || 5 })}
                                        />
                                    </div>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>Cluster Selection Method</label>
                                        <select
                                            className={styles.select}
                                            value={settings.cluster_selection_method}
                                            onChange={(e) => update({ cluster_selection_method: e.target.value })}
                                        >
                                            <option value="eom">EOM (Excess of Mass)</option>
                                            <option value="leaf">Leaf</option>
                                        </select>
                                    </div>
                                </>
                            )}
                            <div className={styles.fieldRow}>
                                <label className={styles.fieldLabel}>Hierarchy Depth</label>
                                <select
                                    className={styles.select}
                                    value={settings.topdown_hierarchy_depth}
                                    onChange={(e) => update({ topdown_hierarchy_depth: e.target.value })}
                                >
                                    <option value="auto">Auto (based on dataset size)</option>
                                    {[1, 2, 3, 4].map((d) => (
                                        <option key={d} value={String(d)}>{d} level{d > 1 ? 's' : ''}</option>
                                    ))}
                                </select>
                            </div>
                            <div className={styles.fieldRow}>
                                <label className={styles.fieldLabel}>Min Sub-Cluster Size</label>
                                <input
                                    className={styles.input}
                                    type="number"
                                    min={5}
                                    max={200}
                                    value={settings.topdown_min_subcluster_size}
                                    onChange={(e) => update({ topdown_min_subcluster_size: parseInt(e.target.value) || 20 })}
                                />
                            </div>
                            <div className={styles.fieldRow}>
                                <label className={styles.fieldLabel}>Top-Down Sample Size</label>
                                <input
                                    className={styles.input}
                                    type="number"
                                    min={3}
                                    max={50}
                                    value={settings.topdown_sample_size}
                                    onChange={(e) => update({ topdown_sample_size: parseInt(e.target.value) || 10 })}
                                />
                                <span className={styles.fieldHint}>Items sampled per cluster for LLM labeling</span>
                            </div>
                        </div>
                    )}
                </div>

                {/* Concept Seeding (Latent Manipulation) */}
                <hr className={styles.divider} />
                <div className={styles.section}>
                    <div className={styles.sectionLabel}>Concept Seeding</div>
                    <div className={styles.fieldRow}>
                        <label className={styles.fieldLabel}>
                            <input
                                type="checkbox"
                                checked={settings.concept_seeding_enabled}
                                onChange={(e) => update({ concept_seeding_enabled: e.target.checked })}
                            />
                            {' '}Auto-seed concepts at upload
                        </label>
                        <span className={styles.fieldHint}>
                            On dataset upload, the LLM proposes orthogonal latent axes (e.g.
                            methodology vs. substance) and a slider in Projection Transform
                            lets you morph the map along each axis.
                        </span>
                    </div>
                    {settings.concept_seeding_enabled && (
                        <div className={styles.fieldRow}>
                            <label className={styles.fieldLabel}>Number of concepts</label>
                            <input
                                className={styles.input}
                                type="number"
                                min={1}
                                max={5}
                                value={settings.concept_seeding_count}
                                onChange={(e) =>
                                    update({
                                        concept_seeding_count: Math.max(
                                            1,
                                            Math.min(5, parseInt(e.target.value) || 3)
                                        ),
                                    })
                                }
                            />
                            <span className={styles.fieldHint}>1–5 axes per dataset</span>
                        </div>
                    )}
                </div>

                {/* ADR-078: default engine for new datasets (deployment tier only) */}
                {mode === 'admin' && (
                    <>
                        <hr className={styles.divider} />
                        <div className={styles.section}>
                            <div className={styles.sectionLabel}>Processing Engine</div>
                            <div className={styles.fieldRow}>
                                <label className={styles.fieldLabel}>Default engine for new datasets</label>
                                <select
                                    className={styles.select}
                                    value={settings.default_engine}
                                    onChange={(e) =>
                                        update({
                                            default_engine: e.target.value === 'v2' ? 'v2' : 'legacy',
                                        })
                                    }
                                >
                                    <option value="legacy">Legacy pipeline (default)</option>
                                    <option value="v2">v2 engine</option>
                                </select>
                                <span className={styles.fieldHint}>
                                    Applies to CSV / Google Sheets uploads and partner push
                                    streams; folder uploads, live folders, live URL sources and
                                    Algorithmic Mirror uploads stay on the legacy pipeline until
                                    their v2 lanes reach parity. v2 datasets do not yet have
                                    cluster colours, thumbnails, the chat agent, concept
                                    projections or the Organized Grid.
                                </span>
                            </div>
                        </div>
                    </>
                )}

                {/* API Keys Section */}
                {(needsOpenAIKey || needsAnthropicKey || needsAzureConfig || needsCohereKey || needsHuggingFaceKey) && (
                    <>
                        <hr className={styles.divider} />
                        <div className={styles.section}>
                            <div className={styles.sectionLabel}>API Keys</div>
                            {needsOpenAIKey && (
                                <div className={styles.fieldRow}>
                                    <label className={styles.fieldLabel}>
                                        OpenAI API Key
                                    </label>
                                    <input
                                        className={styles.input}
                                        type="password"
                                        placeholder="sk-..."
                                        value={settings.openai_api_key}
                                        onChange={(e) =>
                                            update({
                                                openai_api_key: e.target.value,
                                            })
                                        }
                                    />
                                </div>
                            )}
                            {needsAnthropicKey && (
                                <div className={styles.fieldRow}>
                                    <label className={styles.fieldLabel}>
                                        Anthropic API Key
                                    </label>
                                    <input
                                        className={styles.input}
                                        type="password"
                                        placeholder="sk-ant-..."
                                        value={settings.anthropic_api_key}
                                        onChange={(e) =>
                                            update({
                                                anthropic_api_key:
                                                    e.target.value,
                                            })
                                        }
                                    />
                                </div>
                            )}
                            {needsCohereKey && (
                                <div className={styles.fieldRow}>
                                    <label className={styles.fieldLabel}>
                                        Cohere API Key
                                    </label>
                                    <input
                                        className={styles.input}
                                        type="password"
                                        placeholder="co-..."
                                        value={settings.cohere_api_key}
                                        onChange={(e) =>
                                            update({
                                                cohere_api_key: e.target.value,
                                            })
                                        }
                                    />
                                </div>
                            )}
                            {needsHuggingFaceKey && (
                                <>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>
                                            HuggingFace API Token
                                        </label>
                                        <input
                                            className={styles.input}
                                            type="password"
                                            placeholder="hf_..."
                                            value={settings.huggingface_api_token}
                                            onChange={(e) =>
                                                update({
                                                    huggingface_api_token: e.target.value,
                                                })
                                            }
                                        />
                                    </div>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>
                                            HuggingFace Endpoint URL
                                        </label>
                                        <input
                                            className={styles.input}
                                            type="text"
                                            placeholder="https://xxx.us-east-1.aws.endpoints.huggingface.cloud"
                                            value={settings.huggingface_endpoint_url}
                                            onChange={(e) =>
                                                update({
                                                    huggingface_endpoint_url: e.target.value,
                                                })
                                            }
                                        />
                                        <span className={styles.fieldHint}>
                                            Optional. Leave blank for the free serverless Inference API,
                                            or paste a dedicated Inference Endpoint URL to host
                                            large models like Qwen3-8B / F2LLM-14B.
                                        </span>
                                    </div>
                                </>
                            )}
                            {needsAzureConfig && (
                                <>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>
                                            Azure OpenAI API Key
                                        </label>
                                        <input
                                            className={styles.input}
                                            type="password"
                                            placeholder="your-azure-api-key"
                                            value={settings.azure_openai_api_key}
                                            onChange={(e) =>
                                                update({
                                                    azure_openai_api_key: e.target.value,
                                                })
                                            }
                                        />
                                    </div>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>
                                            Azure OpenAI Base URL
                                        </label>
                                        <input
                                            className={styles.input}
                                            type="text"
                                            placeholder="https://your-resource.openai.azure.com"
                                            value={settings.azure_openai_base_url}
                                            onChange={(e) =>
                                                update({
                                                    azure_openai_base_url: e.target.value,
                                                })
                                            }
                                        />
                                    </div>
                                    <div className={styles.fieldRow}>
                                        <label className={styles.fieldLabel}>
                                            Azure API Version
                                        </label>
                                        <input
                                            className={styles.input}
                                            type="text"
                                            placeholder="2024-12-01-preview"
                                            value={settings.azure_openai_api_version}
                                            onChange={(e) =>
                                                update({
                                                    azure_openai_api_version: e.target.value,
                                                })
                                            }
                                        />
                                    </div>
                                </>
                            )}
                        </div>
                    </>
                )}

                {error && <div className={styles.error}>{error}</div>}
                {warnings.map((w, i) => (
                    <div key={i} className={styles.warning}>{w}</div>
                ))}

                <div className={styles.buttonRow}>
                    <button className={styles.cancelBtn} onClick={onClose}>
                        Cancel
                    </button>
                    <button
                        className={styles.saveBtn}
                        onClick={handleSave}
                        disabled={saving}
                    >
                        {saving ? 'Saving...' : 'Save'}
                    </button>
                </div>
            </div>
        </div>
    );
}

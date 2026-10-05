# ADR-008: AI Provider Abstraction (Factory Pattern)

## Status
Accepted

## Date
2026-02-19

## Context
LatentLab needs AI capabilities (text embeddings, chat completions) for its core features. Different deployment contexts need different providers: OpenAI for production, Azure OpenAI for enterprise deployments, Ollama for fully local/offline usage. Hardcoding a single provider would prevent flexibility.

## Decision
Abstract all AI calls behind a `BaseAIProvider` interface in `shared/ai_client/`:

- `shared/ai_client/providers/base.py` — abstract base class defining: `chat_completion()`, `chat_completion_async()`, `embedding()`, `embedding_async()`, `get_bulk_processing_config()`
- `shared/ai_client/providers/openai_provider.py` — OpenAI implementation
- `shared/ai_client/providers/azure_openai_provider.py` — Azure OpenAI implementation
- `shared/ai_client/providers/ollama_provider.py` — Ollama local implementation with model context length caching and auto-configured rate limits (3x RPM for embeddings vs chat)
- `shared/ai_client/factory.py` — factory reads `AI_PROVIDER` env var and returns the appropriate provider
- Provider-specific config (rate limits, model names, base URLs) via environment variables

## Consequences

### Positive
- Switch providers with one env var change
- Same application code runs local (Ollama) and cloud (OpenAI)
- Each provider can optimize for its backend (rate limits, context windows)
- Rate limits are provider-aware

### Negative
- Lowest common denominator API — provider-specific features (function calling, streaming) are harder to expose
- Abstraction adds a layer of indirection for debugging

### Risks
- Provider API changes may require updates to the abstraction layer
- Feature parity between providers is not guaranteed (Ollama models may produce different quality results)

## Related ADRs
- [ADR-009](adr-009-jsonl-batch-ai-processing.md) — batch processing through the provider
- [ADR-011](adr-011-kmeans-clustering.md) — LLM-generated cluster labels

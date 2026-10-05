# ADR-019: OCR as Separate Microservice (Docling)

## Status
Accepted

## Date
2026-02-19

## Context
LatentLab supports uploading diverse file types (PDFs, images, Word docs, PowerPoints, spreadsheets). Extracting text and captions from these formats requires heavy ML dependencies (Docling, SmolVLM for image captioning, MLX for macOS acceleration). Including these in the main processing server would bloat its Docker image and couple lightweight text processing with heavy OCR workloads.

## Decision
Isolate OCR/document parsing into a dedicated optional microservice (`ocr_parser_service/`):

- FastAPI app on port 8085 supporting PDF, images, spreadsheets, code files, presentations
- Uses Docling as the primary parsing engine
- Optional VLM-based image captioning via SmolVLM-256M-Instruct
- Runs either natively on macOS (MPS/MLX acceleration via `make run-parser`) or in Docker (`docker-parser` compose profile)
- Controlled by `OCR_PARSING=true/false` env var — when false, the processing server falls back to basic text extraction (PyMuPDF for PDFs, UTF-8 read for text files)
- Returns structured response with `has_images`, `image_count`, and `[TEXT]/[IMAGE]` delimited content blocks
- Sophisticated error recovery: classifies errors by type (GPU memory, model load, timeout) with per-type retry strategies and exponential backoff
- Health endpoints: `/health` (basic + Ollama connectivity) and `/vlm/health` (VLM diagnostics)
- Vision embedding endpoints: `/embed-image` and `/embed-image-batch` for direct image embedding via nomic-embed-vision-v1.5, generating 768-dim vectors in the same space as nomic-embed-text. Vectors are L2-normalised at the source. The processing server reciprocates by prefixing `search_query: ` and L2-normalising on the text side so the two modalities are actually comparable. Enabled via `PARSER_VISION_EMBEDS=true` in the processing server. See [ADR-046](adr-046-hdbscan-topdown-topics.md)

## Consequences

### Positive
- Heavy ML dependencies isolated from other services
- Optional — system works without it with degraded file support
- Native macOS MPS acceleration for fast local development
- Rich error classification and adaptive retry logic
- Comprehensive health endpoints for diagnostics

### Negative
- Additional service to operate and monitor
- Network latency for every file parse request
- Parser results need caching in the processing server to avoid re-parsing

### Risks
- Parser service downtime silently degrades file support if not monitored
- VLM model loading can be slow on first request

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — microservice architecture
- [ADR-008](adr-008-ai-provider-abstraction.md) — AI provider for VLM captioning
- [ADR-046](adr-046-hdbscan-topdown-topics.md) — nomic-embed-vision integration for image embeddings

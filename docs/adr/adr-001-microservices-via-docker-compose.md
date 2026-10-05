# ADR-001: Microservices via Docker Compose

## Status
Accepted

## Date
2026-02-19

## Context
Latent Lab needs to serve a fast REST API for dataset CRUD while also running long-running, CPU/GPU-intensive embedding generation, clustering, and OCR parsing. A monolithic architecture would couple these workloads, making scaling and resource management difficult. Different parts of the system have different dependency trees (e.g., OCR requires Docling with heavy ML libs, the API server is lightweight).

## Decision
Split the system into distinct services communicating over a private Docker bridge network (`latentlab_network`):

- **App Server** (FastAPI, port 8000): REST API for dataset CRUD, search, auth, thumbnails
- **Processing Server** (Python, ports 8765/8766): WebSocket server for real-time progress + HTTP API for status; runs the 12-step dataset processing pipeline
- **OCR Parser** (FastAPI, port 8085): Optional document parsing and image captioning via Docling
- **PostgreSQL**: Primary relational database
- **MinIO** (local) / **GCP Cloud Storage** (production): Object storage
- **Ollama** (optional): Local LLM inference server

Each service has its own Dockerfile, dependencies, and resource profile. The `shared/` Python package is mounted as a volume for code reuse across Python services.

## Consequences

### Positive
- Independent scaling of API and processing workloads
- Isolation of heavy ML dependencies (OCR, embedding models)
- Services can be restarted independently without affecting others
- Resource limits can be applied per-service
- Clear ownership boundaries per service

### Negative
- Increased operational complexity (multiple containers to monitor)
- Inter-service communication adds network latency
- Local development requires Docker
- Debugging spans multiple containers and log streams

### Risks
- Network partitions between services can cause partial failures
- Shared PostgreSQL database is a coupling point and single point of failure
- Volume-mounted `shared/` package creates implicit coupling between services

## Related ADRs
- [ADR-002](adr-002-dual-protocol-rest-websocket.md) — communication protocol between services
- [ADR-003](adr-003-layered-docker-compose-with-profiles.md) — compose file organization
- [ADR-019](adr-019-ocr-microservice.md) — OCR parser as a separate service
- [ADR-022](adr-022-uv-python-dependencies.md) — shared package dependency management

# ADR-015: Flat Text Chunks with Sister Index

## Status
Accepted

## Date
2026-02-19

## Context
Embedding models have context window limits (e.g., 8191 tokens for OpenAI text-embedding-ada-002). Long documents (PDFs, large text files) exceed this limit. Each chunk needs its own embedding for granular similarity search, but the UI also needs to reassemble the full document for display.

## Decision
Store long documents as multiple sibling `Object` records sharing a `sisters` field:

- `Object.sisters: Mapped[Optional[int]]` — all chunks from the same source document share the same `sisters` value (a `sister_index`)
- `processing_server/utils/data.py` `create_converted_data()` splits text chunks into sibling records
- Each chunk gets its own embedding, enabling granular semantic search
- The UI can group chunks by `sisters` to reconstruct the full document
- Chunks inherit metadata from the parent (title, date, link, image, group/MIME type)
- `get_data_from_folder()` returns text as a list of chunks per item; `create_converted_data()` expands this into flat records

## Consequences

### Positive
- Respects embedding model context limits
- Granular search results (matches specific sections, not entire documents)
- Full document reassembly possible via sister_index grouping
- Simple flat table structure (no parent/child hierarchy)

### Negative
- Increases row count significantly (one document becomes many rows)
- Duplicate metadata per chunk (title, date, link, image all repeated)
- `sister_index` is an integer with no foreign key constraint
- Chunk boundaries may split semantic content mid-paragraph

### Risks
- Very large documents produce many chunks, potentially skewing visualization density

## Related ADRs
- [ADR-012](adr-012-postgresql-json-embeddings.md) — embeddings stored per chunk
- [ADR-009](adr-009-jsonl-batch-ai-processing.md) — batch embedding of all chunks

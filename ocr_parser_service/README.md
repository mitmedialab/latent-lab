# Universal File Parser Service

A FastAPI service that provides universal file parsing with optional Ollama-based embedding generation. This service runs on Python 3.14 and uses the Docling library for high-quality document extraction.

## Supported File Types

| Category | Extensions | Description |
|----------|------------|-------------|
| **Text/Code** | `.py`, `.js`, `.ts`, `.txt`, `.md`, `.json`, `.html`, `.css`, `.yaml`, `.sql`, `.c`, `.cpp`, `.java`, `.go`, `.rs`, `.rb`, `.php`, etc. | Parsed as text with code-aware chunking |
| **Spreadsheets** | `.csv`, `.xlsx`, `.xls` | Converted to CSV representation, chunked by rows |
| **Documents** | `.pdf`, `.docx`, `.pptx` | Processed via Docling with OCR support |
| **Images** | `.png`, `.jpg`, `.jpeg`, `.heic`, `.webp`, `.gif`, `.bmp`, `.tiff` | Loaded for multimodal embedding |

## API Endpoints

### Health Check
```
GET /health
```
Returns service status, Ollama connection status, and configuration.

### List Supported Types
```
GET /supported-types
```
Returns all supported file extensions grouped by category.

### Parse Single File
```
POST /parse
Content-Type: multipart/form-data
```
Parse a single file and return extracted text/chunks.

### Parse Batch (Primary Endpoint)
```
POST /parse-batch
Content-Type: multipart/form-data
```
Parse multiple files in parallel. This is the main endpoint used by Latent Lab.

### Parse with Embeddings
```
POST /parse-and-embed?generate_embeddings=true
Content-Type: multipart/form-data
```
Parse files and generate embeddings via Ollama.

### Vision Embedding (nomic-embed-vision)
```
POST /embed-image
Content-Type: multipart/form-data
```
Generate a 768-dim nomic-embed-vision embedding for a single image. Returns an embedding in the same vector space as nomic-embed-text.

```
POST /embed-image-batch
Content-Type: multipart/form-data
```
Generate embeddings for multiple images in a single request.

## Configuration

Environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `PARSER_EMBEDS` | `false` | Enable Ollama embedding generation |
| `OLLAMA_BASE_URL` | `http://ollama:11434` | Ollama API endpoint |
| `OLLAMA_EMBEDDING_MODEL` | `nomic-embed-text` | Ollama model for embeddings |
| `OLLAMA_TIMEOUT` | `120` | Timeout for Ollama requests (seconds) |
| `PDF_BATCH_WORKERS` | `4` | Number of parallel file processing workers |
| `PORT` | `8080` in `main.py`; **`8085` wherever the service is deployed** — the compose file sets `PORT=8085`, `run_native.sh` defaults to it, and `OCR_PARSER_URL` points at 8085 | Service port |
| `IMAGE_CAPTIONING` | `true` | Enable MLX VLM image captioning |
| `IMAGE_VLM_REPO` | `HuggingFaceTB/SmolVLM-256M-Instruct` | VLM model for image captioning |
| `IMAGE_CAPTION_PROMPT` | (see below) | Custom prompt for image captioning |
| `VISION_EMBED_MODEL` | `nomic-ai/nomic-embed-vision-v1.5` | HuggingFace model ID for vision embedding |

### Image Captioning

Standalone images are automatically captioned using MLX VLM (SmolVLM by default). This generates a detailed text description that can be:
- Embedded for semantic search
- Used for image retrieval
- Displayed as alt-text

The default caption prompt is:
> "Describe this image in detail. Include the main subjects, colors, composition, and any text visible in the image."

You can customize this with the `IMAGE_CAPTION_PROMPT` environment variable.

### Vision Embedding (nomic-embed-vision)

The parser service can generate image embeddings using nomic-embed-vision-v1.5, which shares the same 768-dimensional embedding space as nomic-embed-text. This allows images and text to be compared directly in the same vector space without text captioning.

- Runs natively on macOS with MPS (Apple Silicon) acceleration
- Thread-locked GPU serialization (same pattern as VLM captioning)
- Model is loaded on first request and cached in memory
- Enable in the processing server with `PARSER_VISION_EMBEDS=true`

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    Universal File Parser Service                 │
├─────────────────────────────────────────────────────────────────┤
│  FastAPI Server (main.py)                                        │
│  ├── /parse-batch      → Batch file processing                  │
│  ├── /parse-and-embed  → Parse + Ollama embeddings              │
│  ├── /parse            → Single file processing                 │
│  ├── /embed-image      → Vision embedding (nomic-embed-vision)  │
│  └── /embed-image-batch→ Batch vision embedding                 │
├─────────────────────────────────────────────────────────────────┤
│  UniversalFileParser (parser.py)                                 │
│  ├── ThreadPoolExecutor for parallel processing                 │
│  └── Ollama integration for embeddings                          │
├─────────────────────────────────────────────────────────────────┤
│  File Handlers (file_handlers/)                                  │
│  ├── TextHandler      → .py, .js, .txt, .md, etc.              │
│  ├── SpreadsheetHandler → .csv, .xlsx, .xls                    │
│  ├── DocumentHandler  → .pdf, .docx, .pptx (via Docling)       │
│  └── ImageHandler     → .png, .jpg, .heic, etc.                │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Ollama Service                                │
│  (for embedding generation when PARSER_EMBEDS=true)             │
└─────────────────────────────────────────────────────────────────┘
```

## Usage with Latent Lab

Enable the parser in your `.env` file:

```bash
# Enable universal file parser
OCR_PARSING=true

# Optionally, let parser generate embeddings via Ollama
PARSER_EMBEDS=true
```

When `OCR_PARSING=true`:
- All supported file types are routed to this service
- Files are processed in parallel for faster ingestion
- PDFs get OCR support for scanned documents
- Spreadsheets are chunked by rows with headers
- Code files use structure-aware chunking

When `PARSER_EMBEDS=true`:
- The parser generates embeddings via Ollama
- Reduces round-trips between services
- Uses the same embedding model as configured for Ollama

## Running Locally (Development)

```bash
# Install dependencies
pip install -r requirements.txt

# Start the server (the port the rest of the stack expects)
PORT=8085 uvicorn main:app --host 0.0.0.0 --port 8085 --reload
# or, from the repository root, the native macOS launcher (venv + custom docling + MLX):
make run-parser
```

## Docker

The service is included in the Latent Lab docker-compose configuration:

```bash
# The parser sits behind its own profile; add it to the dev stack with:
docker compose --profile local-storage --profile docker-parser up -d
```

The service will be available at `http://localhost:8085` (the processing
server reaches it as `http://ocr-parser:8085`, the default `OCR_PARSER_URL`).

## Response Format

### Parse Response
```json
{
  "filename": "document.pdf",
  "text": "Extracted text content...",
  "chunks": [
    {
      "id": 0,
      "text": "Chunk text with context",
      "raw_text": "Original chunk text",
      "page_numbers": [1, 2],
      "title": "Section Title"
    }
  ],
  "file_category": "document",
  "success": true,
  "processing_time": 2.5,
  "has_images": true,
  "image_count": 3
}
```

### Batch Response
```json
{
  "results": [...],
  "processing_time_seconds": 5.2,
  "files_processed": 10,
  "files_successful": 10
}
```

### Parse with Embeddings Response
```json
{
  "results": [
    {
      "filename": "document.pdf",
      "text": "...",
      "embedding": [0.123, -0.456, ...],
      ...
    }
  ],
  "model_id": "nomic-embed-text",
  "embedding_dim": 768,
  "processing_time_seconds": 8.3,
  "files_processed": 5,
  "files_successful": 5
}
```

## Licensing: PyMuPDF

This service depends on [PyMuPDF](https://github.com/pymupdf/PyMuPDF)
(`requirements.txt`, `requirements-native.txt`), which is licensed under the
**GNU AGPL-3.0** (or a commercial license from Artifex). It is the only
service in the repository that does; the app server, processing server and
generate worker do not install it.

It is used in `file_handlers/document_handler.py` for two things the default
PDFium-based path does not cover:

- **`is_mostly_image_pdf`** — a preflight that counts extractable characters so
  scanned PDFs go to OCR. If PyMuPDF is not importable the preflight is skipped
  and conversion proceeds without it.
- **`_extract_text_with_pymupdf`** — a fallback for PDFs whose embedded fonts
  PDFium cannot decode (typically LaTeX documents with subset Computer Modern
  fonts), where the first pass returns raw font dictionaries instead of text.

What that means for you:

- Running this service as-is, from this repository's source, is fine: the rest
  of the service is MIT, which is compatible with the AGPL.
- If you **distribute** an image or bundle that contains this service together
  with PyMuPDF, or **offer a modified version of it over a network**, the AGPL's
  terms apply to that combined work — in practice, you must make the complete
  corresponding source available under the AGPL.
- If that is not acceptable, remove the `PyMuPDF` line from the requirements
  files. The service still starts and parses; what you lose is the scanned-PDF
  preflight and readable text from PDFs with undecodable embedded fonts.

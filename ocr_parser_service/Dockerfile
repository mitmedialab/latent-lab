# Universal File Parser Service - Python 3.14
# Supports: text, code, spreadsheets, documents, images
# Uses Ollama for embeddings
# IMPORTANT: Uses CUSTOM DOCLING from ./custom_docling folder

FROM python:3.14-rc-slim

# Set working directory
WORKDIR /app

# Install system dependencies for document/image processing
# Note: libgl1 replaces libgl1-mesa-glx in Debian Trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpoppler-cpp-dev \
    poppler-utils \
    tesseract-ocr \
    tesseract-ocr-eng \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    libgomp1 \
    curl \
    # For python-docx and office documents
    libxml2-dev \
    libxslt1-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies (excluding docling - installed separately)
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy custom docling and install it
COPY custom_docling /app/custom_docling
RUN pip install --no-cache-dir -e /app/custom_docling

# Copy application code (after docling to leverage caching)
COPY . .

# Create directories for temporary files
RUN mkdir -p /app/tmp /tmp/parser_output

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV PARSER_EMBEDS=false
ENV OLLAMA_BASE_URL=http://ollama:11434
ENV OLLAMA_EMBEDDING_MODEL=nomic-embed-text
ENV PDF_BATCH_WORKERS=4
ENV PORT=8080

# Health check. Probes GET /health so an in-process deadlock (single worker, no
# self-recovery) is detected instead of the container silently hanging. Uses
# ${PORT} rather than a literal port so it follows whatever port the service
# binds to (defaults to 8080 here, but honors a runtime-injected $PORT). curl is
# installed above. Generous --start-period covers ML model loading on startup.
# NOTE: run the container with a restart policy (docker: --restart unless-stopped,
# compose: restart: unless-stopped) so an unhealthy/exited container auto-recovers.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:${PORT}/health || exit 1

# Expose port
EXPOSE ${PORT}

# Run the FastAPI server
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT}"]

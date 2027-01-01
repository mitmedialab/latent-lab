# generate-worker (ADR-073 §7.2): multi-stage build modeled on
# processing_server/Dockerfile — dependencies compiled in the "builder"
# stage, runtime ships only site-packages + app code (no compilers, no uv
# cache). Build context is the repo root.
#
# Differences from the processing-server image, on purpose:
# - No torch/torchvision (no TORCH_VARIANT): this worker never runs local
#   inference — embedding is scheduled onto processing-server workers.
# - No poppler / git: collectors fetch HTTP APIs and pages, not PDFs or
#   working trees.
# - No exposed ports and no entrypoint.sh: main.py carries its own
#   wait-for-DB retry loop.
# - No browser: web_fetch is plain HTTP (httpx). The `playwright install
#   chromium` step once kept here "for future JS rendering" shipped ~400 MB
#   of Chromium plus Playwright's LGPL ffmpeg build that nothing launched.

# ---------------------------------------------------------------------------
# Builder stage: compile/install all Python dependencies
# ---------------------------------------------------------------------------
FROM python:3.10-slim-bookworm AS builder

RUN echo "Acquire::http::Pipeline-Depth 0;" > /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::http::No-Cache true;" >> /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::BrokenProxy    true;" >> /etc/apt/apt.conf.d/99custom

# Build-time-only system dependencies (dropped from the runtime stage)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy uv directly from the official image
COPY --from=ghcr.io/astral-sh/uv:0.6.13 /uv /uvx /bin/

# Copy the shared directory
COPY /shared /shared/

# Copy the manifest (no lockfile: the install resolves its pins at build time)
COPY /generate_worker/pyproject.toml /app/

# Set the working directory to /app
WORKDIR /app

# Set environment variable to use system Python by default
ENV UV_SYSTEM_PYTHON=1

# Install shared package first - make sure to use system path
RUN uv pip install -e /shared

# Install dependencies
RUN uv pip install -r pyproject.toml

# ---------------------------------------------------------------------------
# Runtime stage
# ---------------------------------------------------------------------------
FROM python:3.10-slim-bookworm

RUN echo "Acquire::http::Pipeline-Depth 0;" > /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::http::No-Cache true;" >> /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::BrokenProxy    true;" >> /etc/apt/apt.conf.d/99custom

# Runtime system dependencies: only the CA bundle for the collectors' HTTPS
# fetches — no build-essential, no poppler, no git, no browser libraries.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Bring over the installed Python environment (packages + entry points)
# from the builder stage.
COPY --from=builder /usr/local/lib/python3.10/site-packages /usr/local/lib/python3.10/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy the shared directory (the editable install in the builder references
# /shared by path, so it must exist here too)
COPY /shared /shared/
COPY ./shared/badproxy /etc/apt/apt.conf.d/99fixbadproxy

# Set the working directory to /app
WORKDIR /app

# Copy the rest of generate_worker into the container
COPY /generate_worker /app

# Ensure Python output is sent straight to the container logs without buffering.
# Without this, log messages can be lost when the process is killed (e.g. OOM).
ENV PYTHONUNBUFFERED=1

# Set Python path to include app and shared directories
ENV PYTHONPATH="/app:/shared:${PYTHONPATH:-}"

# Create symbolic link for shared module in site-packages
RUN ln -sf /shared /usr/local/lib/python3.10/site-packages/shared

# No ports (ADR-073: the worker claims jobs from Postgres; nothing dials in).
# main.py waits for the database itself, so no entrypoint script is needed.
CMD ["python", "main.py"]

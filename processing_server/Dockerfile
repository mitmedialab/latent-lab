# Multi-stage build: dependencies are compiled in the "builder" stage; the
# runtime stage ships only site-packages + app code (no compilers, no uv
# cache). This keeps the deployable image a fraction of the single-stage size.
#
# No browser: nothing in this image launches one (TikTok captions come from
# TikTok's oEmbed endpoint), so the `playwright install chromium` step that
# used to put Chromium and Playwright's LGPL ffmpeg build here is gone.
#
# TORCH_VARIANT=cpu (default) installs CPU-only PyTorch wheels (~200MB vs
# ~2.5GB with the bundled CUDA/cuDNN libraries pulled in by the default PyPI
# wheels). The processing-server never runs GPU inference in Docker
# deployments (the GPU-capable OCR parser is a separate image), so CPU
# wheels are the right default. To restore the GPU wheels:
#   docker build --build-arg TORCH_VARIANT=cuda ...

# ---------------------------------------------------------------------------
# Builder stage: compile/install all Python dependencies
# ---------------------------------------------------------------------------
FROM python:3.10-slim-bookworm AS builder

ARG TORCH_VARIANT=cpu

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

# Copy the manifest. There is no lockfile: the install below resolves the
# manifest's pins at build time (the same way the Electron launcher does).
COPY /processing_server/pyproject.toml /app/

# Set the working directory to /app
WORKDIR /app

# Set environment variable to use system Python by default
ENV UV_SYSTEM_PYTHON=1

# Pre-install CPU-only torch/torchvision from the PyTorch index. The +cpu
# builds satisfy the torch>=2.5.0 / torchvision>=0.20.0 constraints in
# pyproject.toml, so the main install below leaves them in place instead of
# pulling the CUDA builds from PyPI.
RUN if [ "$TORCH_VARIANT" = "cpu" ]; then \
        uv pip install torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cpu; \
    fi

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

# Runtime system dependencies: PDF tooling (poppler, for pdf2image), the
# Liberation fonts (poppler and pypdfium2 substitute them for the base-14
# faces when a PDF embeds no fonts, so those thumbnails still show text),
# and git for URL-sourced live datasets. No build-essential, and none of
# the X11 / GTK libraries the chromium that Playwright used to install
# needed — nothing here launches a browser.
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-liberation \
    ca-certificates \
    poppler-utils \
    git \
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

# Copy the rest of processing_server into the container
COPY /processing_server /app

# Ensure Python output is sent straight to the container logs without buffering.
# Without this, log messages can be lost when the process is killed (e.g. OOM).
ENV PYTHONUNBUFFERED=1

# Set Python path to include app and shared directories
ENV PYTHONPATH="/app:/shared:${PYTHONPATH:-}"

# Create symbolic link for shared module in site-packages
RUN ln -sf /shared /usr/local/lib/python3.10/site-packages/shared

# Set the environment variables
ARG GOOGLE_CREDENTIALS_PATH
ARG SENDGRID_API_KEY
ARG OPENAI_API_KEY

# Create necessary directories
RUN mkdir -p /app/tmp

# Make entrypoint.sh executable
RUN chmod +x /app/entrypoint.sh

# Use the entrypoint script
ENTRYPOINT ["/app/entrypoint.sh"]

# Expose the websocket port
EXPOSE 8765

# Run the command to start the server
CMD ["python", "main.py"]

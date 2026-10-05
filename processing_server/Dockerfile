# Multi-stage build: dependencies are compiled in the "builder" stage; the
# runtime stage ships only site-packages + app code + the chromium browser
# (no compilers, no uv cache). This keeps the deployable image a fraction of
# the single-stage size.
#
# TORCH_VARIANT=cpu (default) installs CPU-only PyTorch wheels (~200MB vs
# ~2.5GB with the bundled CUDA/cuDNN libraries pulled in by the default PyPI
# wheels). The processing-server never runs GPU inference in Docker
# deployments (the GPU-capable OCR parser is a separate image), so CPU
# wheels are the right default. To restore the GPU wheels:
#   docker build --build-arg TORCH_VARIANT=cuda ...

# Install playwright browsers to a fixed path so they can be copied between
# stages (the default is under /root/.cache, which is easy to lose).
# ---------------------------------------------------------------------------
# Builder stage: compile/install all Python dependencies + chromium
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

# Copy pyproject.toml and uv.lock if they exist
COPY /processing_server/pyproject.toml /processing_server/uv.lock* /app/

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

# Install the playwright browser for algorithmic mirror processing (this can
# be commented out if not running algorithmic mirror). Only chromium is
# launched by the code — installing all three engines (chromium + firefox +
# webkit, ~1GB) is unnecessary.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install chromium

# ---------------------------------------------------------------------------
# Runtime stage
# ---------------------------------------------------------------------------
FROM python:3.10-slim-bookworm

RUN echo "Acquire::http::Pipeline-Depth 0;" > /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::http::No-Cache true;" >> /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::BrokenProxy    true;" >> /etc/apt/apt.conf.d/99custom

# Runtime system dependencies: chromium's shared libraries, PDF tooling
# (poppler), and git for URL-sourced live folder datasets. No build-essential.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 \
    libatk-bridge2.0-0 \
    libgtk-3-0 \
    libdrm2 \
    libxcomposite1 \
    libxdamage1 \
    libxrandr2 \
    libgbm1 \
    libasound2 \
    libxshmfence1 \
    libnspr4 \
    libcups2 \
    libx11-xcb1 \
    libx11-6 \
    libxcb1 \
    libxext6 \
    libxfixes3 \
    libxrender1 \
    libxtst6 \
    libglib2.0-0 \
    libdbus-1-3 \
    libatk1.0-0 \
    libxss1 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    fonts-liberation \
    ca-certificates \
    wget \
    poppler-utils \
    git \
    && rm -rf /var/lib/apt/lists/*

# Bring over the installed Python environment (packages + entry points) and
# the chromium browser from the builder stage.
COPY --from=builder /usr/local/lib/python3.10/site-packages /usr/local/lib/python3.10/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /ms-playwright /ms-playwright
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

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

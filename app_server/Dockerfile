# Multi-stage build: dependencies are compiled in the "builder" stage; the
# runtime stage ships only site-packages + app code (no compilers, no uv
# cache). This keeps the deployable image a fraction of the single-stage size.
#
# TORCH_VARIANT=cpu (default) installs CPU-only PyTorch wheels (~200MB vs
# ~2.5GB with the bundled CUDA/cuDNN libraries pulled in by the default PyPI
# wheels). The app-server never runs GPU inference in Docker deployments, so
# CPU wheels are the right default. To restore the GPU wheels:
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
    && rm -rf /var/lib/apt/lists/*

# Copy uv directly from the official image
COPY --from=ghcr.io/astral-sh/uv:0.6.13 /uv /uvx /bin/

# Copy the shared directory
COPY /shared /shared/

# Copy pyproject.toml and uv.lock if they exist
COPY /app_server/pyproject.toml /app_server/uv.lock* /app/

# Set the working directory to /app
WORKDIR /app

# Set environment variable to use system Python by default
ENV UV_SYSTEM_PYTHON=1

# Pre-install CPU-only torch from the PyTorch index. 2.6.0+cpu satisfies the
# torch==2.6.0 pin in pyproject.toml, so the main install below leaves it in
# place instead of pulling the CUDA build from PyPI.
RUN if [ "$TORCH_VARIANT" = "cpu" ]; then \
        uv pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu; \
    fi

# Install shared package first - make sure to use system path
RUN uv pip install -e /shared

# Install dependencies
RUN uv pip install -r pyproject.toml

# NOTE: no `playwright install` here. app_server imports the playwright
# package but never launches a browser, so the ~1GB of browser binaries the
# old image shipped were dead weight. If a future feature needs one, add:
#   RUN playwright install chromium

# ---------------------------------------------------------------------------
# Runtime stage
# ---------------------------------------------------------------------------
FROM python:3.10-slim-bookworm

RUN echo "Acquire::http::Pipeline-Depth 0;" > /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::http::No-Cache true;" >> /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::BrokenProxy    true;" >> /etc/apt/apt.conf.d/99custom

# Runtime system dependencies only (no build-essential)
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Bring over the installed Python environment (packages + entry points like
# uvicorn/alembic) from the builder stage.
COPY --from=builder /usr/local/lib/python3.10/site-packages /usr/local/lib/python3.10/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy the shared directory (the editable install in the builder references
# /shared by path, so it must exist here too)
COPY /shared /shared/
COPY ./shared/badproxy /etc/apt/apt.conf.d/99fixbadproxy

# Set the working directory to /app
WORKDIR /app

# Copy the rest of app_server into the container
COPY /app_server /app

# Make entrypoint script executable
RUN chmod +x /app/entrypoint.sh

# Set Python path to include app and shared directories
ENV PYTHONPATH="/app:/shared:${PYTHONPATH:-}"

# Create symbolic link for shared module in site-packages
RUN ln -sf /shared /usr/local/lib/python3.10/site-packages/shared

# Set the environment variables
ARG GOOGLE_CREDENTIALS_PATH
ARG SENDGRID_API_KEY
ARG OPENAI_API_KEY

# Create necessary directories
RUN mkdir -p /app/reducers

# Expose the port that the server will listen on
EXPOSE 8000

# Set entrypoint to our script
ENTRYPOINT ["/app/entrypoint.sh"]

# Run the command to start the server
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]

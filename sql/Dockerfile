# Unified Database Management Dockerfile
FROM python:3.10-slim-bookworm


RUN echo "Acquire::http::Pipeline-Depth 0;" > /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::http::No-Cache true;" >> /etc/apt/apt.conf.d/99custom && \
    echo "Acquire::BrokenProxy    true;" >> /etc/apt/apt.conf.d/99custom

# No system build dependencies needed: psycopg2-binary ships as a prebuilt
# manylinux wheel (bundled libpq) and pg8000 is pure Python, so
# build-essential/libpq-dev (~350MB) were dead weight in this image.

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.6.13 /uv /uvx /bin/
ENV UV_SYSTEM_PYTHON=1

# Set working directory
WORKDIR /app

# Copy shared library components needed for database connection and models
COPY ./shared/pyproject.toml /shared/pyproject.toml
COPY ./shared/setup.py /shared/setup.py
COPY ./shared/database /shared/database/
COPY ./shared/utils /shared/utils/
COPY ./shared/ai_client /shared/ai_client/
# shared.auth is imported by the encrypt_existing_secrets migration (ADR-057
# D.4) to encrypt secrets at rest during `alembic upgrade head`.
COPY ./shared/auth /shared/auth/
COPY ./shared/badproxy /etc/apt/apt.conf.d/99fixbadproxy

# Copy all SQL-related files (migrations, scripts, config)
COPY ./sql/migrations /app/migrations/
COPY ./sql/scripts /app/scripts/
COPY ./sql/alembic.ini /app/alembic.ini

# Install shared package first
RUN uv pip install -e /shared

# Install all dependencies needed for database operations.
# cryptography is required by shared.auth.crypto (Fernet) for ADR-057
# encryption-at-rest, invoked by the encrypt_existing_secrets migration.
#
# EVERY version is PINNED, aligned with the app/processing image pins where
# the package appears there. This image used to install bare package names,
# which made every rebuild a dependency lottery: the first rebuild that
# resolved SQLAlchemy 2.x broke `manage_db.py init` in production (CREATE
# DATABASE inside a transaction — see the fix in scripts/manage_db.py).
# The static pin-check in tests/test_deploy_entrypoints.py fails if a bare
# name ever reappears here.
RUN uv pip install \
    sqlalchemy==2.0.15 \
    alembic==1.13.1 \
    psycopg2-binary==2.9.10 \
    pg8000==1.29.6 \
    python-dotenv==1.0.0 \
    cloud-sql-python-connector==1.2.3 \
    tqdm==4.65.0 \
    scikit-learn==1.5.2 \
    openai==1.65.4 \
    tiktoken==0.8.0 \
    aiohttp==3.10.11 \
    cryptography==43.0.3

# Set Python path
ENV PYTHONPATH="/app:/shared:${PYTHONPATH:-}"

# Create symbolic link for shared module in site-packages
RUN ln -sf /shared /usr/local/lib/python3.10/site-packages/shared

# Default command runs the database manager
CMD ["python", "scripts/manage_db.py", "--help"] 
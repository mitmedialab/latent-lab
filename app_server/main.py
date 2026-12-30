import mimetypes
import json
import pickle
import os
import io
from datetime import datetime 
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
import pandas as pd
import csv
from fastapi import FastAPI, File, Form, UploadFile, Depends, HTTPException, Query, status, Request, Response, APIRouter, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from typing import List, Annotated, Dict, Optional, Any
from pydantic import BaseModel
from dotenv import load_dotenv
from tqdm import tqdm
import lap
import math
import multiprocessing
import time
import websockets

import unicodedata
import re
import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
import traceback

import torch
import torch.nn.functional as F
from transformers import AutoImageProcessor, AutoModel
from PIL import Image

import openai
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright
from asyncio import Semaphore

from bs4 import BeautifulSoup
from dateutil import parser as date_parser

from shared.utils.logging import get_logger
from shared.utils.file_types import SUPPORTED_EXTENSIONS

from pathlib import Path
import shutil

load_dotenv()

# Get logger instance
logger = get_logger()

# Vision model loading disabled - migrated to AI provider system
# Vision model code removed - migrated to AI provider system
#     try:
#         vision_processor = AutoImageProcessor.from_pretrained(NOMIC_VISION_MODEL_TRANS)
#         vision_model = AutoModel.from_pretrained(
#             NOMIC_VISION_MODEL_TRANS, trust_remote_code=True
#         )
#         logger.info("Vision model loaded successfully.")
#     except Exception as e:
#         logger.error(f"Failed to load vision model: {e}")

from utils import (
    public_mapping_to_dict,
    convert_fields,
    normalize_field_map,
    dict_to_csv_string,
    csv_string_to_dict_list,
)

from utils.slug_generator import generate_dataset_slug

from format.fields import extract_fields
from shared.drive import get_data_from_google_sheets
from shared.storage.operations import (
    upload_csv,
    get_file,
    file_exists,
    upload_file,
    list_files_in_folder,
)
from shared.storage.content_links import (
    content_storage_key,
    is_legacy_store_link,
    normalize_object_link,
    parse_content_link,
)
from shared.database.utils import (
    get_projects_topic_assignment,
    TopicTreeHierarchy
)
from shared.ai_client import (
    get_embedding_response,
    get_chat_completion_response,
    get_ai_client,
    get_embedding_model,
    get_chat_model,
)
from shared.ai_client.settings_schema import PipelineSettings
from shared.ai_client.settings import build_dataset_settings_seed
from shared.engine_routing import (
    EngineDecision,
    EngineUnavailable,
    apply_engine_decision,
    decide_engine,
    describe_decision,
    get_default_engine,
    normalize_engine,
)
from shared.auth.roles import can_set_dataset_visibility, effective_public, is_admin, require_admin
from shared.auth.internal_token import HEADER_NAME as INTERNAL_HEADER_NAME, internal_token
from shared.image_client import (
    get_image_response,
    is_image_generation_available,
)
from shared.database import (
    get_database,
    DatasetTable,
    ObjectTable,
    ReducerTable,
    ReducedObjectTable,
    reducer_association_table,
    TopicTable,
    Logins,
    Object,
    Dataset,
    Topic,
    Reducer,
    ReducedObject,
    ReducedTopic,
    CentroidEmbedding,
    SystemSettings,
    topic_association_table,
    ConceptProjection,
    ConceptProjectionVariant,
    ConceptProjectionTable,
    ConceptProjectionVariantTable,
    SessionLocal,
)
import shared.database.models.auth
# ADR-074: per-deployment ingest doors. Gates are route dependencies (see
# app_gating) — never body checks, because the social-media merge endpoint
# calls upload_sheet() as a plain function.
from shared.app_registry import (
    UPLOAD_FOLDER,
    UPLOAD_LIVE_FOLDER,
    UPLOAD_LIVE_URL,
    UPLOAD_MIRROR,
    UPLOAD_SHEET,
    get_active_app,
)
from app_gating import require_live_source_method, require_upload_method
from shared.processing import (
    load_from_reducer,
    process_reduced_objects,
    create_reducer,
    process_reduced_topics,
)
from shared.auth.repositories.user_repository import UserRepository

from sqlalchemy.orm import Session
from sqlalchemy import select, or_, inspect, text, func
from sqlalchemy.exc import SQLAlchemyError
from urllib.parse import quote, urlparse

# Thumbnail/Atlas utility functions
def get_atlas_key(dataset_slug: str, atlas_index: int) -> str:
    """Generate storage key for an atlas."""
    return f"thumbnails/{dataset_slug}/atlas_{atlas_index}.png"

def get_atlas_metadata_key(dataset_slug: str) -> str:
    """Generate storage key for atlas metadata."""
    return f"thumbnails/{dataset_slug}/atlas_metadata.json"

# API Routes
# ==========

# ADR-057 boot check: refuse to start in non-dev environments
# unless LATENTLAB_ENCRYPTION_KEYS is set. Dev falls back to a
# documented dev key with a loud warning.
from shared.auth.crypto import assert_key_configured  # noqa: E402
from shared.auth.crypto import encrypt as crypto_encrypt  # noqa: E402
assert_key_configured()

app = FastAPI(
    # Branded per deployment (ADR-074): "Latent Lab API", "Algorithmic Mirror API", ...
    title=f"{get_active_app().display_name} API",
    version="0.1.0",
)

# Self-hosted object store: make sure the bucket exists, and is private,
# before the first upload (no-op on GCS; ADR-083). The wait is
# LATENTLAB_OBJECT_STORE_WAIT — the compose stacks and the desktop launcher
# set it, so a store still booting is waited for; tests leave it at 0.
from shared.storage.bootstrap import ensure_bucket as _ensure_object_store_bucket  # noqa: E402


@app.on_event("startup")
def _prepare_object_store() -> None:
    _ensure_object_store_bucket()


from api.v1.router import api_router
from api.v1.tenants.router import (
    auth_router as tenant_auth_router,
    sources_router as tenant_sources_router,
)
from api.v1.auth.utils import verify_next_auth_jwt
from shared.auth.api_key import looks_like_api_key, parse_bearer, verify_api_key
from telemetry_events import router as telemetry_events_router
from api.v1.generate.router import router as generate_router
import live_folder_browse
app.include_router(api_router)
# Tenant routers carry their own prefixes (/v1/auth and /tenants).
app.include_router(tenant_auth_router)
app.include_router(tenant_sources_router)
# Unversioned session telemetry endpoint (POST /telemetry-events).
app.include_router(telemetry_events_router)
# Generate — agentic dataset collection (ADR-073), /generate/*.
app.include_router(generate_router)


# ---------------------------------------------------------------------------
# Agent-friendly discovery (ADR-055).
# A small public manifest at the API root so an LLM agent (or any
# discovery client) can bootstrap from the deployment URL alone.
# Behind the proxy this lives at https://<deploy>/api/.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Public URL resolution.
# Behind nginx, ``request.base_url`` reflects the in-container bind
# (``http://localhost:8000``) — useless for URLs we hand to a browser
# or an agent. Honour ``PUBLIC_BASE_URL`` (set in compose) as the
# authoritative public host, falling back to ``request.base_url`` only
# in local dev where the API is hit directly.
# Convention: ``PUBLIC_BASE_URL`` is the public host root WITHOUT the
# ``/api`` proxy prefix, e.g. ``https://latentlab.example.com``.
# We append ``/api`` for FastAPI-side routes and bare paths for
# Next.js routes.
# ---------------------------------------------------------------------------


def _public_root(request: Request) -> str:
    """Public host root, no trailing slash, no ``/api`` suffix."""
    env = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if env:
        return env[:-4] if env.endswith("/api") else env
    base = str(request.base_url).rstrip("/")
    return base[:-4] if base.endswith("/api") else base


def _api_root(request: Request) -> str:
    """Public URL of the FastAPI surface (always ends with ``/api``)."""
    return f"{_public_root(request)}/api"


@app.get("/", tags=["discovery"], summary="API root manifest")
def api_root_manifest(request: Request) -> dict:
    """Lightweight discovery manifest for agents.

    Returns the auth scheme, the bootstrap URL for the device-code
    flow, the OpenAPI spec URL, doc links, and a short catalogue of
    the most-used operations. An agent that knows just the deployment
    URL can fetch this and figure out how to talk to the API.

    See ADR-055 for the design and `docs/agent-quickstart.md` for the
    LLM-targeted recipe.
    """
    api = _api_root(request)
    public = _public_root(request)
    return {
        "name": app.title,
        "version": app.version,
        "openapi_url": f"{api}/openapi.json",
        "docs_url": "https://github.com/mitmedialab/latent-lab/blob/main/docs/spec-api-keys.md",
        "agent_quickstart_url": "https://github.com/mitmedialab/latent-lab/blob/main/docs/agent-quickstart.md",
        "auth": {
            "scheme": "Bearer",
            "token_prefix": "lk_live_",
            "bootstrap": {
                # OAuth-style device-authorization flow (ADR-055).
                "type": "device_code",
                "start_url": f"{api}/v1/auth/device/start",
                "poll_url": f"{api}/v1/auth/device/poll",
                "verification_url": f"{public}/device",
            },
            "manage_keys_url": f"{public}/account",
        },
        "operations": {
            "list_datasets": {"method": "GET", "path": f"{api}/dataset"},
            "get_dataset": {"method": "GET", "path": f"{api}/dataset/{{id}}"},
            "upload_csv": {
                "method": "POST",
                "path": f"{api}/upload/sheet",
                "content_type": "multipart/form-data",
                "fields": ["file", "name", "description"],
            },
            "upload_folder": {
                "method": "POST",
                "path": f"{api}/upload/folder",
                "content_type": "multipart/form-data",
            },
            "create_live_url_dataset": {
                "method": "POST",
                "path": f"{api}/create-live-url-dataset",
                "content_type": "application/json",
            },
            "list_source_types": {
                "method": "GET",
                "path": f"{api}/live-source-types",
            },
            "get_dataset_source": {
                "method": "GET",
                "path": f"{api}/dataset/{{id}}/source",
            },
            "patch_dataset_source": {
                "method": "PATCH",
                "path": f"{api}/dataset/{{id}}/source",
                "content_type": "application/json",
            },
            "rename_dataset": {
                "method": "PATCH",
                "path": f"{api}/dataset/{{id}}/name",
                "content_type": "application/json",
                "fields": ["name"],
            },
            "force_sync_dataset": {
                "method": "POST",
                "path": f"{api}/dataset/{{id}}/sync-now",
            },
            "rotate_webhook_secret": {
                "method": "POST",
                "path": f"{api}/dataset/{{id}}/source/rotate-webhook-secret",
            },
            "search": {
                "method": "GET",
                "path": f"{api}/dataset/{{id}}/search",
            },
            "patch_dataset_settings": {
                "method": "PATCH",
                "path": f"{api}/dataset/{{id}}/settings",
            },
            "reprocess": {
                "method": "POST",
                "path": f"{api}/dataset/{{id}}/reprocess",
            },
        },
        "limits": {
            "device_code_ttl_seconds": 900,
            "default_api_key_lifetime_days": 365,
        },
    }

# Health check endpoint
@app.get("/health")
def health_check(session: Session = Depends(get_database)):
    try:
        session.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}
    except Exception as e:
        logger.error(f"/health: database check failed: {e}")
        return JSONResponse(status_code=503, content={"status": "error", "db": "unavailable"})

# # DO NOT DELETE THIS
# Browser origins allowed to call the API with credentials. The local and
# Docker-internal origins are always allowed; a deployment whose browser
# reaches the API on a different origin than the page adds its public
# origin(s) with CORS_ORIGINS (comma-separated). A same-origin reverse proxy
# needs none.
_LOCAL_ORIGINS = [
    "http://127.0.0.1:3000",
    "http://localhost:3000",
    "http://localhost:8000",  # Add for direct access
    "http://0.0.0.0:3000",    # Add for Docker networking
    "http://client:3000",     # Add internal Docker service name
]


def _cors_origins() -> list:
    configured = [
        o.strip().rstrip("/")
        for o in os.environ.get("CORS_ORIGINS", "").split(",")
    ]
    return _LOCAL_ORIGINS + [
        o for o in configured if o and o not in _LOCAL_ORIGINS
    ]


origins = _cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# gzip for JSON bodies >= 1 KB (the map's per-point payloads compress ~10x;
# SSE and binary responses pass through — see gzip_json.py).
from gzip_json import JSONGZipMiddleware

# Level 3: measured on a 4000-row stream page, 1780 KB → 192 KB in 6 ms vs
# 167 KB in 10 ms at level 5 — the CPU matters more than the 15% of bytes
# when several maps load at once on one worker.
app.add_middleware(JSONGZipMiddleware, minimum_size=1024, compresslevel=3)


def compact_json_response(payload) -> Response:
    """Serialise ``payload`` ourselves (no whitespace, no jsonable_encoder
    walk) — for the large per-point lists, FastAPI's generic encoder pass
    over every value of every row is a measurable share of the request."""
    return Response(
        content=json.dumps(payload, separators=(",", ":")),
        media_type="application/json",
    )

# Resolve the requester from either NextAuth session or a personal
# API key (ADR-054). Returns User or None — never raises — because
# many existing endpoints treat None as "not signed in" rather than
# returning 401 themselves.
def get_current_user(
    request: Request,
    session: Session = Depends(get_database)
):
    """
    Extract and verify the user from a personal API key (Bearer
    ``lk_…``) or the NextAuth.js session (cookie / non-``lk_``
    Bearer JWT). Returns the User on success or None on any failure.

    Falls through to auto-creating from a valid JWT payload if the
    user row is missing (e.g. after a DB reset) — same legacy
    behaviour the prior implementation had.
    """
    # 1. Personal API key path (ADR-054). Fast prefix check before DB.
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    bearer = parse_bearer(auth_header) if auth_header else None
    if bearer and looks_like_api_key(bearer):
        resolution = verify_api_key(bearer, session)
        if resolution is None:
            logger.debug("API key rejected (unknown / revoked / expired)")
            return None
        return resolution.user

    # 2. NextAuth JWT path — preserved behaviour, including auto-create.
    try:
        payload = verify_next_auth_jwt(request)
        user_id = payload.get('sub')
        if not user_id:
            logger.warning("JWT payload missing 'sub' field")
            return None

        user_repo = UserRepository(session)
        user = user_repo.get_user_by_id(int(user_id))

        if not user:
            email = payload.get('email')
            if email:
                user = user_repo.get_user_by_email(email)
            if not user and email:
                logger.info(f"Auto-creating user from JWT: {email}")
                user = user_repo.create_user(
                    email=email,
                    full_name=payload.get('name') or payload.get('full_name'),
                    username=payload.get('username'),
                )
            if not user:
                logger.warning(f"User with ID {user_id} not found and could not be auto-created")
                return None

        return user
    except HTTPException as e:
        logger.debug(f"Auth check failed: {e.detail}")
        return None
    except Exception as e:
        logger.error(f"Unexpected auth error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return None


def require_dataset_read_access(dataset, current_user):
    """404 for a missing dataset, 401/403 for a private dataset the
    caller doesn't own. Public datasets pass for everyone, including
    anonymous callers."""
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if dataset.public:
        return
    if not current_user:
        raise HTTPException(
            status_code=401, detail="Unauthorized access to private dataset"
        )
    if str(current_user.id) != str(dataset.owner_id):
        raise HTTPException(
            status_code=403, detail="Unauthorized access to private dataset"
        )


def require_dataset_owner(dataset, current_user):
    """404 for a missing dataset, 401 for anonymous, 403 for non-owners.
    Public visibility does not grant mutation rights."""
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")
    if str(current_user.id) != str(dataset.owner_id):
        raise HTTPException(
            status_code=403, detail="Only the dataset owner can perform this action"
        )


def require_signed_in(current_user):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return current_user


def require_admin_user(current_user):
    """401 for anonymous, 403 for a signed-in non-admin."""
    require_signed_in(current_user)
    if not is_admin(current_user):
        raise HTTPException(
            status_code=403, detail="Admin role required for this endpoint."
        )
    return current_user


# Dataset-row columns only the owner (or an admin) may read: they identify
# the person behind a map, which a visitor to a PUBLIC dataset has no
# business learning. ``email`` is the deprecated pre-owner_id copy.
_OWNER_ONLY_DATASET_KEYS = ("owner_email", "email")


def _dataset_public_dict(dataset, current_user) -> dict:
    """``public_mapping_to_dict`` of a dataset row with the owner-only
    columns nulled for anyone who is not its owner or an admin."""
    body = public_mapping_to_dict(dataset.__dict__)
    owner = current_user is not None and (
        str(current_user.id) == str(dataset.owner_id) or is_admin(current_user)
    )
    if not owner:
        for key in _OWNER_ONLY_DATASET_KEYS:
            if key in body:
                body[key] = None
    return body


def _internal_headers() -> dict:
    """Header proving a processing-server control call comes from this
    deployment's app server (``shared.auth.internal_token``); empty when
    AUTH_SECRET is unset, so an unconfigured dev stack keeps working."""
    token = internal_token()
    return {INTERNAL_HEADER_NAME: token} if token else {}


# A dataset slug: lowercase letters, digits and hyphens, 3–101 characters,
# starting with a letter or digit. It is a URL path segment and the prefix
# every stored object of the dataset is keyed by, so it is validated on the
# doors that accept one from the client (sheet, folder, Mirror) and must be
# free — the unique index (migration b7c8d9e0f1a2) backs the check.
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{2,100}$")


def _validate_new_slug(session: Session, slug) -> str:
    """422 for a malformed slug, 409 for one a dataset already carries.
    Runs BEFORE any storage write so a refused upload leaves no blobs
    behind."""
    if not isinstance(slug, str) or not SLUG_PATTERN.match(slug):
        raise HTTPException(
            status_code=422,
            detail=(
                "slug must be 3-101 characters of lowercase letters, digits "
                "and hyphens, starting with a letter or digit"
            ),
        )
    if DatasetTable().get_record_by_slug(session, slug) is not None:
        raise HTTPException(status_code=409, detail="slug already exists")
    return slug


# ── Thumbnail / atlas access ──
#
# The map hands deck.gl the atlas URL as a bare string; deck.gl fetches it
# with no credentials, so on a cross-origin stack (dev, the desktop app)
# the request carries no session cookie. A PRIVATE dataset's tiles are
# therefore reachable through a short-lived capability the gated
# ``GET /dataset/{slug}/atlas`` route puts on each URL (``?sig=``), an
# HMAC under AUTH_SECRET of the dataset id and an expiry; a session or API
# key works as well. Public datasets need neither.
THUMBNAIL_TOKEN_TTL_SECONDS = 24 * 60 * 60


def _thumbnail_access_token(dataset_id: int, expires_at: Optional[int] = None) -> Optional[str]:
    secret = (os.environ.get("AUTH_SECRET") or "").strip().encode("utf-8")
    if not secret:
        return None
    exp = int(expires_at if expires_at is not None else time.time() + THUMBNAIL_TOKEN_TTL_SECONDS)
    mac = hmac.new(secret, f"thumbnails:{int(dataset_id)}:{exp}".encode("utf-8"), hashlib.sha256)
    return f"{exp}.{mac.hexdigest()[:40]}"


def _thumbnail_token_valid(dataset_id: int, token: Optional[str]) -> bool:
    if not token:
        return False
    # The map's useAtlas appends its cache-buster with a second "?", so the
    # query value may read "<token>?v=3&t=…" — the token is what precedes it.
    token = token.split("?", 1)[0].strip()
    exp_text, _, _mac = token.partition(".")
    if not exp_text.isdigit() or int(exp_text) < time.time():
        return False
    expected = _thumbnail_access_token(dataset_id, int(exp_text))
    return expected is not None and hmac.compare_digest(expected, token)


def _require_thumbnail_access(dataset, current_user, request: Request) -> None:
    """Read access as ``require_dataset_read_access`` grants it, or a valid
    ``?sig=`` capability for this dataset."""
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if dataset.public:
        return
    if current_user is not None and (
        str(current_user.id) == str(dataset.owner_id) or is_admin(current_user)
    ):
        return
    if _thumbnail_token_valid(dataset.id, request.query_params.get("sig")):
        return
    if not current_user:
        raise HTTPException(status_code=401, detail="Unauthorized access to private dataset")
    raise HTTPException(status_code=403, detail="Unauthorized access to private dataset")


def _signed_thumbnail_url(dataset, url: str) -> str:
    """``url`` with the capability appended for a private dataset; public
    datasets keep their plain URL."""
    if dataset.public:
        return url
    token = _thumbnail_access_token(dataset.id)
    return f"{url}?sig={token}" if token else url


# ── Local-file serving ──
#
# Only a dataset whose items ARE files on this server's disk may have a
# ``file://`` link served: the legacy live-folder watcher and the v2 file
# sources (folder, git, gdrive — ``shared.live_sources.FILE_SOURCE_TYPES``),
# and then only a file inside that dataset's own tree. A ``file://`` value
# in a CSV cell or a push payload is data, never a path to open.


def _container_path(path: str) -> str:
    """Links store HOST paths; in Docker the folder is readable at the
    /app/datasets mount instead, so translate the prefix (same convention
    as the processing server's path conversion)."""
    host_datasets = os.getenv("DATASETS_PATH", "")
    if host_datasets and os.path.exists("/app/datasets") and path.startswith(host_datasets):
        return path.replace(host_datasets, "/app/datasets", 1)
    return path


def _dataset_local_tree(dataset) -> Optional[str]:
    """Realpath of the on-disk tree a dataset's ``file://`` links may point
    into, or None when the dataset is not a local file source."""
    import serving_v2
    from shared.live_sources import FILE_SOURCE_TYPES, working_tree_path

    source_type = (getattr(dataset, "source_type", None) or "").strip()
    if serving_v2.is_v2_dataset(dataset):
        if source_type not in FILE_SOURCE_TYPES:
            return None
    elif dataset.data_type != "live_folder":
        return None
    root = dataset.folder_path
    if not root and source_type == "folder":
        root = dataset.source_url
    if not root and source_type in ("git", "gdrive"):
        root = working_tree_path(dataset.id)
    if not root:
        return None
    return os.path.realpath(_container_path(str(root)))


def _topic_dataset_id(session: Session, topic_id: int) -> Optional[int]:
    """The dataset a legacy topic row or a v2 topic node (wire id) belongs
    to, or None when there is no such topic."""
    import serving_v2

    if serving_v2.is_v2_wire_id(topic_id):
        from shared.database.v2.models import TopicNode, TopicSet

        row = (
            session.query(TopicSet.dataset_id)
            .join(TopicNode, TopicNode.topic_set_id == TopicSet.id)
            .filter(TopicNode.id == serving_v2.from_wire_id(topic_id))
            .first()
        )
        return row[0] if row else None
    row = session.query(Topic.dataset_id).filter(Topic.id == topic_id).first()
    return row[0] if row else None


@app.post(
    "/v1/auth/ws-token",
    tags=["auth"],
    summary="Mint a short-lived WebSocket control token",
    description=(
        "Returns a purpose-scoped token the client attaches to control "
        "messages (rerunUMAP, updateKMeans, updateClusterList, "
        "getProcessorStatus) sent to the processing server's WebSocket. "
        "The browser cannot read the httpOnly session cookie, so this is "
        "the bridge between the NextAuth session and the WS protocol."
    ),
)
def mint_ws_token(current_user = Depends(get_current_user)):
    require_signed_in(current_user)
    from shared.auth.ws_token import WS_TOKEN_TTL_SECONDS, mint_ws_control_token

    return {
        "token": mint_ws_control_token(str(current_user.id)),
        "expires_in": WS_TOKEN_TTL_SECONDS,
    }


@app.get(
    "/v2/dataset/{id}/search",
    tags=["search"],
    summary="Semantic neighbors in a v2-engine dataset",
    description=(
        "Returns the top-k nearest items to the query, embedded with the "
        "dataset's FROZEN space signature (never the deployment default) "
        "and retrieved via pgvector. Ids are wire ids usable with "
        "/object/{id}; x/y are promoted-projection coordinates when a "
        "layout exists."
    ),
)
def v2_dataset_search(
    id: int,
    query: str,
    k: int = Query(10, ge=1, le=100),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    import serving_v2

    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    if not serving_v2.is_v2_dataset(dataset):
        raise HTTPException(
            status_code=400, detail="Dataset is not on the v2 engine"
        )
    try:
        rows = serving_v2.search_items(session, id, query, k=k)
    except serving_v2.V2SearchNotReady:
        return {"results": []}
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    coords = {}
    projection = serving_v2._promoted_projection(session, id)
    if projection is not None and rows:
        from shared.database.v2.models import ProjectionPoint

        for point in (
            session.query(ProjectionPoint)
            .filter(
                ProjectionPoint.projection_id == projection.id,
                ProjectionPoint.unit_id.in_([r["item_id"] for r in rows]),
            )
            .all()
        ):
            coords[point.unit_id] = (point.x, point.y)

    return {
        "results": [
            {
                "id": r["wire_id"],
                "title": r["title"],
                "link": r["link"],
                "score": r["score"],
                "x": coords.get(r["item_id"], (None, None))[0],
                "y": coords.get(r["item_id"], (None, None))[1],
            }
            for r in rows
        ]
    }


@app.get(
    "/v2/dataset/{id}/items/{wire_id}/neighbors",
    tags=["search"],
    summary="Nearest neighbours of one item in a v2-engine dataset",
    description=(
        "Top-k items closest to the given item by cosine over its stored "
        "document vector in the dataset's FROZEN primary space (no query "
        "is embedded, so no provider call). The item itself is excluded. "
        "Ids are wire ids usable with /object/{id}; x/y are promoted-"
        "projection coordinates when a layout exists. Empty results while "
        "the item is still being embedded."
    ),
)
def v2_item_neighbors(
    id: int,
    wire_id: int,
    k: int = Query(8, ge=1, le=50),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    import serving_v2

    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    if not serving_v2.is_v2_dataset(dataset):
        raise HTTPException(status_code=400, detail="Dataset is not on the v2 engine")
    if not serving_v2.is_v2_wire_id(wire_id):
        raise HTTPException(status_code=404, detail="Unknown item")
    try:
        rows = serving_v2.neighbor_items(
            session, id, serving_v2.from_wire_id(wire_id), k=k
        )
    except serving_v2.V2SearchNotReady:
        return {"results": []}

    coords = {}
    projection = serving_v2._promoted_projection(session, id)
    if projection is not None and rows:
        from shared.database.v2.models import ProjectionPoint

        for point in (
            session.query(ProjectionPoint)
            .filter(
                ProjectionPoint.projection_id == projection.id,
                ProjectionPoint.unit_id.in_([r["item_id"] for r in rows]),
            )
            .all()
        ):
            coords[point.unit_id] = (point.x, point.y)

    return {
        "results": [
            {
                "id": r["wire_id"],
                "title": r["title"],
                "link": r["link"],
                "score": r["score"],
                "x": coords.get(r["item_id"], (None, None))[0],
                "y": coords.get(r["item_id"], (None, None))[1],
            }
            for r in rows
        ]
    }


# FastAPI endpoint that returns the datasets visible to the caller
@app.get(
    "/dataset",
    tags=["datasets"],
    summary="List the datasets visible to the caller",
    description=(
        "Anonymous callers get every PUBLIC dataset — the home screen lists "
        "them without a session, exactly like a public dataset's map opens "
        "without one. A signed-in caller (NextAuth session or personal API "
        "key — see ADR-054) also gets the datasets they own. Each row "
        "includes id, name, slug, status, created_at."
    ),
)
def get_all_datasets(
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()

    # Query object counts per dataset in a single query
    object_counts = dict(
        session.query(Object.dataset_id, func.count(Object.id))
        .group_by(Object.dataset_id)
        .all()
    )

    # v2 datasets keep their rows in the v2 item table (no legacy objects):
    # count those too, or every v2 tile reads "0 points".
    import serving_v2

    all_datasets = dataset_table.get_all_records(session)
    v2_counts = {}
    v2_ids = [d.id for d in all_datasets if serving_v2.is_v2_dataset(d)]
    if v2_ids:
        try:
            v2_counts = serving_v2.active_item_counts(session, v2_ids)
        except Exception as e:  # a missing v2 schema must not break the list
            logger.warning(f"GET /dataset: v2 item counts unavailable: {e}")
            session.rollback()

    results = []
    uid = str(current_user.id) if current_user is not None else None
    for dataset in all_datasets:
        if uid is None:
            # Anonymous: public rows only. Private rows — ownerless legacy
            # ones included — never leave the server for a visitor.
            visible = bool(dataset.public)
        else:
            # Owned + public rows. Ownerless rows (legacy manual-upload
            # datasets predating owner_id) are shown to admins only, so an
            # admin can curate them; single-user deployments keep their
            # homescreen because pre-existing users were backfilled to admin.
            visible = bool(
                dataset.public
                or str(dataset.owner_id) == uid
                or (not dataset.owner_id and is_admin(current_user))
            )
        if not visible:
            continue
        d = _dataset_public_dict(dataset, current_user)
        d["num_objects"] = (
            v2_counts.get(dataset.id, 0)
            if dataset.id in v2_ids
            else object_counts.get(dataset.id, 0)
        )
        results.append(d)
    return results



# FastAPI endpoint returns a specific dataset by its ID
@app.get(
    "/dataset/{id}",
    tags=["datasets"],
    summary="Get one dataset by id",
    description=(
        "Returns the dataset row including its current `status`. "
        "Agents poll this after upload until status == 'complete'."
    ),
)
def get_dataset(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    body = _dataset_public_dict(dataset, current_user)
    # v2 datasets keep their rows in the v2 item table; the list endpoint
    # counts them (phase A) and the single-row GET agents poll must agree.
    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        try:
            body["num_objects"] = serving_v2.active_item_counts(session, [dataset.id]).get(dataset.id, 0)
        except Exception as e:  # a missing v2 schema must not break the row
            logger.warning(f"GET /dataset/{id}: v2 item count unavailable: {e}")
            session.rollback()
    return body


# FastAPI endpoint to get dataset processing progress
@app.get("/dataset/{id}/progress")
def get_dataset_progress(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Get processing progress for a dataset from the processing server"""
    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    # v2 datasets are built by the job queue, which the legacy processor's
    # progress map never sees: answer from the job table instead (step /
    # total_steps / progress / message, the same document the tile renders).
    try:
        import serving_v2

        if serving_v2.is_v2_dataset(dataset):
            return serving_v2.get_progress(session, dataset)
    except Exception as e:
        logger.error(f"Error computing v2 progress for dataset {id}: {e}")
        session.rollback()
    try:
        processing_server_url = os.getenv("PROCESSING_SERVER_URL", "http://processing-server:8766")
        # The processing-server runs the pipeline and this HTTP API in the
        # same asyncio loop. During short sync sections (provider health
        # check, JSONL prep over tens of thousands of rows, periodic GIL
        # contention) the loop is unavailable for a few seconds. A 2s
        # timeout fires in those windows and we surface "Unable to fetch
        # progress" in the UI — confusing the user into thinking the
        # pipeline is dead when it's just briefly busy. 10s is the
        # smallest budget that swallows the typical sync window without
        # masking a genuine processing-server outage.
        response = requests.get(f"{processing_server_url}/progress/{id}", timeout=10)

        if response.status_code == 200:
            return response.json()
        else:
            return {
                "step": 0,
                "total_steps": 12,
                "progress": 0,
                "message": "No progress information available"
            }
    except Exception as e:
        logger.error(f"Error fetching progress for dataset {id}: {e}")
        return {
            "step": 0,
            "total_steps": 12,
            "progress": 0,
            "message": "Unable to fetch progress"
        }


# FastAPI endpoint to delete a dataset (only owner can delete)
@app.delete("/dataset/{id}")
def delete_dataset(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """
    Delete a dataset and all its associated data.
    Only the dataset owner can delete their dataset.
    Entire operation runs in a single DB transaction.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        # --- 1. Fetch dataset and check ownership ---
        dataset = (
            session.query(Dataset)
            .filter(Dataset.id == id)
            .first()
        )

        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        if str(current_user.id) != str(dataset.owner_id):
            raise HTTPException(
                status_code=403,
                detail="Only the dataset owner can delete this dataset",
            )

        logger.info(f"User {current_user.id} deleting dataset {id}")

        # --- Phase 1: Mark as "deleting" so processing server stops touching it ---
        dataset.status = "deleting"
        session.commit()

        # --- Phase 2: Tell processing server to stop watching / cancel processing ---
        try:
            processing_server_url = os.getenv("PROCESSING_SERVER_URL", "http://processing-server:8766")
            stop_resp = requests.post(
                f"{processing_server_url}/stop-watching/{id}",
                timeout=5,
                headers=_internal_headers(),
            )
            logger.info(f"Stop-watching response for dataset {id}: {stop_resp.json()}")
        except Exception as stop_err:
            logger.warning(f"Could not notify processing server for dataset {id}: {stop_err}")

        # --- Phase 3: Cascading delete ---
        # Re-fetch dataset in case the session state changed
        dataset = session.query(Dataset).filter(Dataset.id == id).first()
        if not dataset:
            return {"success": True, "message": f"Dataset {id} already deleted", "dataset_id": id}

        # --- 2. Introspect existing tables once ---
        inspector = inspect(session.bind)
        all_tables = set(inspector.get_table_names())

        metadata_table_names = []
        hyphen_name = f"metadata-table-{id}"
        underscore_name = f"metadata_{id}"

        if hyphen_name in all_tables:
            metadata_table_names.append(hyphen_name)
        if underscore_name in all_tables:
            metadata_table_names.append(underscore_name)

        # --- 3. Delete metadata table rows (drop happens after commit) ---
        for metadata_table_name in metadata_table_names:
            # Delete rows referencing this dataset (if column exists)
            delete_metadata_rows_sql = text(
                f'DELETE FROM "{metadata_table_name}" WHERE dataset_id = :dataset_id'
            )
            session.execute(delete_metadata_rows_sql, {"dataset_id": id})

        # --- 4. Find reducers associated with this dataset ---
        reducers = (
            session.query(Reducer)
            .filter(Reducer.datasets.any(id=id))
            .all()
        )
        reducer_ids = [r.id for r in reducers]

        # --- 5. Remove reducer associations ---
        if reducer_ids:
            session.query(reducer_association_table).filter(
                reducer_association_table.c.reducer_id.in_(reducer_ids)
            ).delete(synchronize_session=False)

        # --- 6. Remove reduced objects ---
        if reducer_ids:
            session.query(ReducedObject).filter(
                or_(
                    ReducedObject.dataset_id == id,
                    ReducedObject.reducer_id.in_(reducer_ids),
                )
            ).delete(synchronize_session=False)

        # --- 7. Remove reduced topics ---
        if reducer_ids:
            session.query(ReducedTopic).filter(
                ReducedTopic.reducer_id.in_(reducer_ids)
            ).delete(synchronize_session=False)

        # --- 8. Remove reducers themselves ---
        if reducer_ids:
            session.query(Reducer).filter(
                Reducer.id.in_(reducer_ids)
            ).delete(synchronize_session=False)

        # --- 9. Remove topic associations for objects in this dataset ---
        object_ids_subq = (
            select(Object.id)
            .where(Object.dataset_id == id)
            .subquery()
        )

        topic_assoc_delete = topic_association_table.delete().where(
            topic_association_table.c.object_id.in_(
                select(object_ids_subq.c.id)
            )
        )
        session.execute(topic_assoc_delete)

        # --- 10. Optional: remove csv_data rows if table exists ---
        if "csv_data" in all_tables:
            csv_delete_sql = text(
                """
                DELETE FROM csv_data
                WHERE object_id IN (
                    SELECT id FROM object WHERE dataset_id = :dataset_id
                )
                """
            )
            session.execute(csv_delete_sql, {"dataset_id": id})

        # --- 11. Optional: remove additional_metadata rows if table exists ---
        if "additional_metadata" in all_tables:
            add_meta_delete_sql = text(
                """
                DELETE FROM additional_metadata
                WHERE object_id IN (
                    SELECT id FROM object WHERE dataset_id = :dataset_id
                )
                """
            )
            session.execute(add_meta_delete_sql, {"dataset_id": id})

        # --- 12. Remove objects ---
        session.query(Object).filter(
            Object.dataset_id == id
        ).delete(synchronize_session=False)

        # --- 13. Remove topics ---
        session.query(Topic).filter(
            Topic.dataset_id == id
        ).delete(synchronize_session=False)

        # --- 14. Remove centroid embeddings ---
        session.query(CentroidEmbedding).filter(
            CentroidEmbedding.dataset_id == id
        ).delete(synchronize_session=False)

        # --- 14b. Purge v2-engine rows (delete-path parity, Phase 4). The
        # v2 schema deliberately has no FK into the legacy dataset table,
        # so nothing cascades — without this, a deleted v2 dataset leaks
        # its items/chunks/embeddings/jobs forever. Retained raw batches
        # live in object storage — capture their keys before the source
        # rows go, delete the blobs after commit (best-effort). ---
        from shared.database.v2.models import Source as V2SourceRow
        from shared.database.v2.purge import purge_v2_dataset

        v2_raw_batch_keys = [
            key
            for (config,) in session.query(V2SourceRow.config).filter(
                V2SourceRow.dataset_id == id
            )
            for key in (config or {}).get("raw_batches") or []
        ]
        purge_v2_dataset(session, id)

        # --- 15. Finally remove dataset itself ---
        session.delete(dataset)

        # Commit all changes
        session.commit()

        # --- Drop metadata tables after commit (DDL requires AccessExclusiveLock,
        # doing it outside the main transaction avoids deadlocks) ---
        for metadata_table_name in metadata_table_names:
            try:
                session.execute(
                    text(f'DROP TABLE IF EXISTS "{metadata_table_name}"')
                )
                session.commit()
            except Exception as drop_err:
                session.rollback()
                logger.warning(f"Failed to drop metadata table {metadata_table_name}: {drop_err}")

        # Best-effort: drop retained raw batches from object storage (their
        # keys were captured before the source rows were purged).
        if v2_raw_batch_keys:
            from shared.storage.operations import delete_file

            for key in v2_raw_batch_keys:
                try:
                    delete_file(key)
                except Exception as blob_err:
                    logger.warning(
                        f"Failed to delete retained raw batch {key}: {blob_err}"
                    )

        logger.info(f"Dataset {id} completely removed from database")

        return {
            "success": True,
            "message": f"Dataset {id} successfully deleted",
            "dataset_id": id,
        }

    except HTTPException:
        # Re-raise FastAPI errors as-is (these shouldn't rollback)
        raise
    except SQLAlchemyError as e:
        session.rollback()
        logger.error(f"SQLAlchemy error deleting dataset {id}: {e}")
        # Reset status so dataset isn't stuck as "deleting"
        try:
            ds = session.query(Dataset).filter(Dataset.id == id).first()
            if ds:
                ds.status = "error"
                session.commit()
        except Exception:
            session.rollback()
        raise HTTPException(
            status_code=500,
            detail="Database error while deleting dataset",
        )
    except Exception as e:
        session.rollback()
        logger.error(f"Unexpected error deleting dataset {id}: {e}")
        # Reset status so dataset isn't stuck as "deleting"
        try:
            ds = session.query(Dataset).filter(Dataset.id == id).first()
            if ds:
                ds.status = "error"
                session.commit()
        except Exception:
            session.rollback()
        raise HTTPException(
            status_code=500,
            detail="Failed to delete dataset",
        )


# FastAPI endpoint returns a specific dataset by its slug
@app.get("/dataset/slug/{slug}")
def get_dataset_by_slug(
    slug: str,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    require_dataset_read_access(dataset, current_user)
    return _dataset_public_dict(dataset, current_user)


# FastAPI endpoint retrieves reduced data points for a dataset
def _v2_base_overlay_rows(session, dataset, addl, current_user) -> list:
    """Comparative overlays on a v2 BASE: each overlay (v2 or legacy) is
    placed with the base's promoted projection model (phase J); one from
    another embedding space is skipped loudly, never mis-plotted. ACL on
    every overlay is the same public-or-owner gate as the base."""
    import serving_v2

    dataset_table = DatasetTable()
    rows: list = []
    for addl_dataset_id in addl or []:
        addl_dataset = dataset_table.get_record_by_id(session, addl_dataset_id)
        if addl_dataset is None:
            raise HTTPException(status_code=404, detail=f"Dataset {addl_dataset_id} not found")
        if not addl_dataset.public:
            if not current_user or str(current_user.id) != addl_dataset.owner_id:
                raise HTTPException(
                    status_code=401,
                    detail="Unauthorized access to additional dataset",
                )
        try:
            rows += serving_v2.overlay_rows(session, dataset, addl_dataset)
        except serving_v2.OverlaySkipped as exc:
            logger.warning(f"dataset {dataset.id}: overlay {addl_dataset_id} skipped: {exc}")
    return rows


def _legacy_base_v2_overlay_rows(session, dataset, reducer, addl_dataset) -> list:
    """A v2 overlay on a LEGACY base (phase L): the overlay's item vectors
    transformed by the base's reducer model; skipped loudly when the
    overlay was embedded elsewhere or the model refuses the vectors."""
    import serving_v2

    try:
        return serving_v2.legacy_overlay_rows(session, dataset, reducer, addl_dataset)
    except serving_v2.OverlaySkipped as exc:
        logger.warning(f"dataset {dataset.id}: v2 overlay {addl_dataset.id} skipped: {exc}")
        return []


@app.get("/dataset/{id}/data")
def get_dataset_data(
    id: int,
    addl: Annotated[list[int] | None, Query()] = None,
    reducer_id: int | None = Query(None),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)

    # Check if the dataset is public or the user has access
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    # v2-engine datasets serve from the promoted projection (Phase 3 compat
    # layer). They have no legacy reducers, and addl overlays project into a
    # reducer space — not supported for v2 until the Phase 5 analysis work,
    # so overlays are skipped loudly rather than served with wrong coords.
    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        if reducer_id is not None:
            # A concept-projection variant (latent manipulation slider):
            # the variant projection's points with its own cluster labels.
            rows = serving_v2.variant_rows(session, dataset, reducer_id)
            if rows is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Reducer {reducer_id} not found for dataset {id}",
                )
            return rows
        rows = serving_v2.get_data(session, dataset)
        return rows + _v2_base_overlay_rows(session, dataset, addl, current_user)

    if reducer_id is not None:
        # Variant reducer (concept projection). Confirm it belongs to this dataset.
        reducer = (
            session.query(Reducer)
            .join(reducer_association_table)
            .filter(reducer_association_table.c.dataset_id == dataset.id)
            .filter(Reducer.id == reducer_id)
            .first()
        )
        if not reducer:
            raise HTTPException(
                status_code=404, detail=f"Reducer {reducer_id} not found for dataset {id}"
            )
    else:
        reducer = dataset_table.get_primary_reducer(session, dataset)
    all_reduced_objects = dataset_table.get_all_reduced_objects(session, dataset, reducer)
    v2_overlay_rows: list = []

    # Debug: Check if sisters field is accessible on the first object
    if all_reduced_objects and len(all_reduced_objects) > 0:
        first_obj = all_reduced_objects[0]
        logger.info(f"First ReducedObject - id: {first_obj.id}, has_sisters_attr: {hasattr(first_obj, 'sisters')}")
        if hasattr(first_obj, 'sisters'):
            logger.info(f"First ReducedObject - sisters value: {first_obj.sisters}, type: {type(first_obj.sisters)}")
        # Also check __dict__ to see what's actually loaded
        if hasattr(first_obj, '__dict__'):
            logger.info(f"First ReducedObject __dict__ keys: {list(first_obj.__dict__.keys())}")
            if 'sisters' in first_obj.__dict__:
                logger.info(f"First ReducedObject __dict__['sisters']: {first_obj.__dict__['sisters']}")

    if addl:
        for addl_dataset_id in addl:
            addl_dataset = dataset_table.get_record_by_id(session, addl_dataset_id)
            if not addl_dataset.public:
                if not current_user or str(current_user.id) != addl_dataset.owner_id:
                    raise HTTPException(
                        status_code=401,
                        detail="Unauthorized access to additional dataset",
                    )

            if serving_v2.is_v2_dataset(addl_dataset):
                # A v2 overlay has no legacy objects to materialize; its
                # item vectors go through this reducer's model instead.
                v2_overlay_rows += _legacy_base_v2_overlay_rows(
                    session, dataset, reducer, addl_dataset
                )
                continue

            # Shared with GET /dataset/{id}/convergence: fetch the overlay's
            # points in this reducer's space, lazily materializing them via
            # load_from_reducer on first use.
            from convergence import ensure_overlay_reduced_objects

            all_reduced_objects += ensure_overlay_reduced_objects(
                session, addl_dataset, reducer
            )

    # Convert SQLAlchemy models to dictionaries to ensure all fields are serialized
    # This is necessary because FastAPI may not serialize all fields, especially nullable ones
    def reduced_object_to_dict(obj: ReducedObject) -> dict:
        """Convert ReducedObject SQLAlchemy model to dictionary with all fields."""
        # Access sisters field - try multiple methods to ensure we get the value
        sisters_value = None
        try:
            # Method 1: Direct attribute access
            sisters_value = obj.sisters
        except AttributeError:
            try:
                # Method 2: getattr with default
                sisters_value = getattr(obj, 'sisters', None)
            except:
                pass
        
        # Method 3: Check __dict__ if still None (for debugging)
        if sisters_value is None and hasattr(obj, '__dict__'):
            # Check if it's in the instance dict (might be unloaded)
            if 'sisters' in obj.__dict__:
                sisters_value = obj.__dict__['sisters']
        
        return {
            "id": obj.id,
            "x": obj.x,
            "y": obj.y,
            "title": obj.title,
            "group": obj.group,
            "date": obj.date.isoformat() if obj.date else None,
            "cluster_topic": obj.cluster_topic,
            "cluster": obj.kmeans_cluster,
            "hdbscan_cluster": getattr(obj, 'hdbscan_cluster', None),
            "kmeans_cluster_topic": getattr(obj, 'kmeans_cluster_topic', None),
            "hdbscan_cluster_topic": getattr(obj, 'hdbscan_cluster_topic', None),
            "sisters": sisters_value,  # Use the value we retrieved
            "sister_points": obj.sister_points if obj.sister_points else [],
            "centroid_point": obj.centroid_point if obj.centroid_point else None,
            "dataset_id": obj.dataset_id,
            "object_id": obj.object_id,
            "reducer_id": obj.reducer_id,
        }
    
    result = [reduced_object_to_dict(obj) for obj in all_reduced_objects] + v2_overlay_rows

    # Debug: Log sample to verify sisters field is being retrieved
    if result and len(result) > 0:
        sample = result[0]
        logger.info(f"Sample reduced object - id: {sample.get('id')}, sisters: {sample.get('sisters')}, has_sisters_key: {'sisters' in sample}")
        # Check a few more to see if any have non-null sisters
        non_null_sisters = [r for r in result[:10] if r.get('sisters') is not None]
        logger.info(f"Objects with non-null sisters (first 10): {len(non_null_sisters)}")
        if non_null_sisters:
            logger.info(f"Example sisters value: {non_null_sisters[0].get('sisters')}")
    
    return result


# ===================== Convergence Lens =====================
# Scalar convergence field over two overlaid datasets (spec: Convergence
# Lens). The heavy lifting lives in app_server/convergence.py; this endpoint
# is auth + guards + parameter plumbing.
@app.get(
    "/dataset/{id}/convergence",
    tags=["search"],
    summary="Convergence field between the primary and an overlaid dataset",
    description=(
        "Computes a grid heatmap over the shared 2D reducer space showing "
        "where the primary dataset and the `addl` overlay converge (dense in "
        "both AND semantically aligned), plus ranked, labeled convergence "
        "regions with representative items from each dataset. "
        "mode=density drops the semantic-affinity term (works across "
        "embedding models); mode=gap highlights regions dense in the primary "
        "but absent from the overlay (white space)."
    ),
)
def get_dataset_convergence(
    id: int,
    addl: int = Query(..., description="Secondary (overlay) dataset id."),
    mode: str = Query("convergence", description="convergence | density | gap"),
    grid: int = Query(128, ge=16, le=256),
    top_n: int = Query(8, ge=1, le=25),
    include_labels: bool = Query(True),
    force: bool = Query(False, description="Bypass and rewrite the cached artifact."),
    bandwidth_frac: float = Query(0.02, gt=0.0, le=0.5),
    density_floor: float = Query(0.05, ge=0.0, le=1.0),
    a_lo: float = Query(0.5, ge=-1.0, le=1.0),
    a_hi: float = Query(0.9, ge=-1.0, le=1.0),
    region_pctile: float = Query(60.0, ge=0.0, lt=100.0),
    # Addendum A1/A3: generic numeric-metadata weighting + region ranking.
    weight_a: Optional[str] = Query(
        None,
        description=(
            "JSON weight spec for the primary dataset's density, e.g. "
            '{"field": "trl", "transform": "linear", '
            '"kernel": {"type": "target", "center": 4.5, "width": 2.0}}.'
        ),
    ),
    weight_b: Optional[str] = Query(
        None,
        description=(
            "JSON weight spec for the overlay dataset's density, e.g. "
            '{"field": "value_usd", "transform": "log10", '
            '"kernel": {"type": "none"}, "dedupe_field": "company"}.'
        ),
    ),
    rank_by: Optional[str] = Query(
        None, description="score (default) | value | value_trl"
    ),
    missing_policy: str = Query("median", description="median | drop | one"),
    preset: Optional[str] = Query(
        None,
        description=(
            "Named weighting preset. 'opportunity' weights the overlay by "
            "log10 value_usd and the primary by a mid-TRL target kernel — "
            "when those fields exist on the respective datasets (missing "
            "fields degrade to unweighted with a warning)."
        ),
    ),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    import convergence as convergence_mod

    if addl == id:
        raise HTTPException(
            status_code=422,
            detail="addl must be a different dataset than the primary — a "
                   "dataset cannot converge with itself.",
        )

    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    # Same public-or-owner gate as GET /dataset/{id}/data, on BOTH datasets.
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )
    addl_dataset = dataset_table.get_record_by_id(session, addl)
    if not addl_dataset:
        raise HTTPException(status_code=404, detail="Additional dataset not found")
    if not addl_dataset.public:
        if not current_user or str(current_user.id) != addl_dataset.owner_id:
            raise HTTPException(
                status_code=401,
                detail="Unauthorized access to additional dataset",
            )

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        # A v2 primary's layout is its promoted projection; the overlay
        # (v2 or legacy) is placed with that projection's model, exactly as
        # the comparative overlay draws it.
        primary_reducer = serving_v2._promoted_projection(session, dataset.id)
        if primary_reducer is None:
            raise HTTPException(
                status_code=404,
                detail="This dataset has no promoted layout yet (still processing?).",
            )
    else:
        primary_reducer = dataset_table.get_primary_reducer(session, dataset)
        if primary_reducer is None:
            raise HTTPException(
                status_code=404, detail="No primary reducer found for this dataset."
            )

    try:
        # Explicit weight specs win per side; a preset fills the rest and
        # supplies the default rank_by (addendum A3).
        spec_a = (
            convergence_mod.WeightSpec.from_json_value(weight_a, "a")
            if weight_a else None
        )
        spec_b = (
            convergence_mod.WeightSpec.from_json_value(weight_b, "b")
            if weight_b else None
        )
        warnings: list = []
        preset_rank = None
        if preset:
            preset_a, preset_b, preset_rank, warnings = (
                convergence_mod.expand_preset(
                    session, dataset, addl_dataset, preset
                )
            )
            spec_a = spec_a or preset_a
            spec_b = spec_b or preset_b
        params = convergence_mod.ConvergenceParams(
            mode=mode,
            grid=grid,
            top_n=top_n,
            bandwidth_frac=bandwidth_frac,
            density_floor=density_floor,
            a_lo=a_lo,
            a_hi=a_hi,
            region_pctile=region_pctile,
            include_labels=include_labels,
            weight_a=spec_a,
            weight_b=spec_b,
            rank_by=rank_by or preset_rank or "score",
            missing_policy=missing_policy,
        )
        return convergence_mod.get_or_compute_convergence(
            session,
            dataset,
            addl_dataset,
            primary_reducer,
            params,
            force=force,
            label_fn=convergence_mod.default_label_fn,
            warnings=warnings,
        )
    except convergence_mod.ConvergenceError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[convergence] Error for datasets {id}/{addl}: {e}")
        raise HTTPException(
            status_code=500, detail="Convergence computation failed"
        )


# ===================== Append New Data to Existing Dataset =====================
class AppendItemsBody(BaseModel):
    items: List[Dict[str, Any]]


@app.post(
    "/dataset/{id}/append",
    # Appends CSV rows; it is the sheet door's sibling and shares its gate.
    dependencies=[Depends(require_upload_method(UPLOAD_SHEET))],
)
def append_items_to_dataset(
    id: int,
    body: AppendItemsBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """
    Append new canonical items to an existing dataset (CSV-backed).
    Canonical item fields include: title, text, date, group, image, link
    Extra metadata fields are preserved and merged into the CSV.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    # Only dataset owner can modify
    if str(current_user.id) != dataset.owner_id:
        raise HTTPException(status_code=403, detail="Only the dataset owner can append data")

    # Only CSV datasets are supported for direct append
    if dataset.data_type != "csv":
        raise HTTPException(status_code=400, detail="Append is only supported for CSV datasets")

    # v2-engine datasets don't keep the legacy converted_data.csv this path
    # rewrites — appending here would fork their content state. Their append
    # door lands with the Phase 4 ingest work.
    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        return _append_items_v2(session, dataset, body.items or [])

    # Load existing CSV (if any)
    key = f"data/{dataset.slug}/converted_data.csv"
    existing_rows: List[Dict[str, Any]] = []
    if file_exists(key):
        try:
            csv_bytes = get_file(key)
            existing_rows = csv_string_to_dict_list(csv_bytes.decode("utf-8"))
        except Exception as e:
            logger.error(f"Failed to read existing CSV for dataset {dataset.slug}: {e}")
            raise HTTPException(status_code=500, detail="Failed to read existing dataset data")

    # Normalize incoming items; keep as-is to preserve canonical keys + metadata
    incoming = body.items or []
    if not isinstance(incoming, list) or len(incoming) == 0:
        raise HTTPException(status_code=400, detail="No items provided")

    # Build unified columns from existing + incoming keys
    existing_columns = set(existing_rows[0].keys()) if existing_rows else set()
    incoming_columns = set()
    for it in incoming:
        if not isinstance(it, dict):
            raise HTTPException(status_code=400, detail="Each item must be an object")
        incoming_columns.update(it.keys())
    all_columns = list(existing_columns.union(incoming_columns))

    # Ensure canonical fields present in header order preference
    canonical_order = ["title", "text", "date", "group", "image", "link"]
    # Move canonical fields to front if present
    ordered_columns = [c for c in canonical_order if c in all_columns] + [c for c in all_columns if c not in canonical_order]

    # Rebuild existing rows to include any new columns (fill with None)
    normalized_existing = []
    for row in existing_rows:
        normalized_existing.append({col: row.get(col) for col in ordered_columns})

    # Normalize incoming rows to the same schema
    normalized_incoming = []
    for row in incoming:
        normalized_incoming.append({col: row.get(col) for col in ordered_columns})

    merged_rows = normalized_existing + normalized_incoming

    # Write merged CSV back to storage
    try:
        csv_string = dict_to_csv_string(merged_rows)
        ok = upload_csv(csv_string, key)
        if not ok:
            raise RuntimeError("Upload returned false")
    except Exception as e:
        logger.error(f"Failed to upload merged CSV for dataset {dataset.slug}: {e}")
        raise HTTPException(status_code=500, detail="Failed to persist appended data")

    # Mark dataset pending to trigger processing server pickup
    try:
        dataset_table.update_record(session, dataset, status="pending")
        session.commit()
    except Exception as e:
        session.rollback()
        logger.error(f"Failed to update dataset status to pending: {e}")
        raise HTTPException(status_code=500, detail="Failed to mark dataset for processing")

    return {"success": True, "appended": len(normalized_incoming), "dataset_id": dataset.id}



def _append_items_v2(session: Session, dataset, incoming: list) -> dict:
    """Append rows to a CSV-backed v2 dataset (ADR-078 follow-up, phase D):
    the same canonical-keyed items the legacy door accepts, translated with
    the source's recorded field map and pushed through the diff engine as a
    DELTA batch (nothing retracts; a row whose identity already exists is a
    modification or a no-op by content hash). The batch is retained like
    the original upload, so /reprocess replays it, and the usual follow-ups
    (place the new points in the promoted layout, update topics, finalize)
    flip the dataset back to complete."""
    from shared.database.v2.models import Source as V2Source
    from shared.ingest import build_deliveries, ensure_primary_space, persist_raw_batch, upsert_batch
    from shared.ingest.engine import schedule_batch_followups

    if not isinstance(incoming, list) or not incoming:
        raise HTTPException(status_code=400, detail="No items provided")
    for it in incoming:
        if not isinstance(it, dict):
            raise HTTPException(status_code=400, detail="Each item must be an object")

    source = (
        session.query(V2Source)
        .filter(V2Source.dataset_id == dataset.id)
        .order_by(V2Source.id)
        .first()
    )
    if source is None or source.adapter_type != "upload":
        raise HTTPException(
            status_code=400,
            detail=(
                "Append is only supported for CSV-backed v2 datasets; live, "
                "push and generated datasets take new rows from their source."
            ),
        )
    config = source.config or {}
    field_map = dict(config.get("field_map") or {})

    # Incoming rows are keyed by canonical field (title, text, date, group,
    # image, link) plus any extra metadata keys; the source's field map says
    # which SOURCE column each canonical field came from, and build_deliveries
    # reads source columns — so translate back, keeping identity and content
    # hashing consistent with the original upload. Unknown extra keys ride
    # through as metadata columns.
    rows = []
    for item in incoming:
        row = dict(item)
        for canonical, column in field_map.items():
            if canonical in row and column and column != canonical and column not in row:
                row[column] = row.pop(canonical)
        rows.append(row)
    for row in rows:
        for column in row:
            field_map.setdefault(column, column)

    deliveries = build_deliveries(
        rows,
        field_map,
        content_columns=config.get("content_columns"),
        key_column=config.get("key_column"),
    )
    if not deliveries:
        raise HTTPException(
            status_code=400,
            detail="None of the items has content in a content column (title / text).",
        )

    settings = dataset.settings or {}
    status = dataset.status
    try:
        space = ensure_primary_space(session, dataset.id, settings)
        result = upsert_batch(session, source, deliveries, space.id, snapshot=False)
        persist_raw_batch(session, source, deliveries)
        if status not in ("processing", "updating"):
            DatasetTable().update_record(session, dataset, status="updating")
            status = "updating"
            session.commit()
        batch_no = len((source.config or {}).get("raw_batches") or [])
        schedule_batch_followups(
            session,
            dataset.id,
            space.id,
            result,
            batch_label=f"append-{batch_no}",
            dataset_status=status,
            dataset_settings=settings,
        )
        session.commit()
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"append[v2] dataset {dataset.id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to append items")

    logger.info(
        f"append[v2] dataset {dataset.id}: {len(result.created)} created, "
        f"{len(result.modified)} modified, {len(result.unchanged)} unchanged, "
        f"{len(result.jobs)} jobs enqueued"
    )
    return {
        "success": True,
        "appended": len(result.created),
        "modified": len(result.modified),
        "unchanged": len(result.unchanged),
        "dataset_id": dataset.id,
        "engine": "v2",
    }


# Datasets with at most this many un-numbered rows get their stream_order
# backfill run inline in /data/bounds (a one-time ~1-3s on the first open).
# Anything larger is backfilled in a background task while bounds returns
# immediately with id-ordered streaming (stream_key="id") for this session.
STREAM_ORDER_INLINE_BACKFILL_MAX = int(
    os.environ.get("STREAM_ORDER_INLINE_BACKFILL_MAX", "25000")
)


def _backfill_stream_order_background(dataset_id: int, reducer_id: int) -> None:
    """Run the stream_order backfill on its own session (BackgroundTasks).

    The advisory lock inside ensure_stream_order makes concurrent
    invocations (double-clicked tile, bounds + /data both scheduling)
    serialise; the losers see zero NULL rows and no-op.
    """
    session = SessionLocal()
    try:
        dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
        reducer = session.query(Reducer).filter(Reducer.id == reducer_id).first()
        if dataset and reducer:
            # blocking=False: if another worker is already backfilling this
            # dataset, bail out instead of queueing on the advisory lock
            # with a pooled connection held.
            DatasetTable().ensure_stream_order(
                session, dataset, reducer, blocking=False
            )
    except Exception:
        logger.exception(
            f"Background stream_order backfill failed for dataset {dataset_id}"
        )
    finally:
        session.close()


@app.get("/dataset/slug/{slug}/data/bounds")
def get_dataset_data_bounds(
    slug: str,
    background_tasks: BackgroundTasks,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Return bounding box + centroid of all reduced objects for the dataset.

    Used by the client to initialise a stable coordinate scale before
    progressive point loading begins. ``stream_key`` tells the client which
    ordering the overview uses — it echoes the value to /data?sort=stream so
    overview and stream stay index-paired:

      * ``"topic"`` — topic-first stream_order (backfill complete, or small
        enough to backfill inline here, one time).
      * ``"id"``    — primary-key order; a large dataset's backfill was
        scheduled in the background instead of blocking this request (which
        is awaited during SSR, so blocking here stalls first paint).
    """
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        return serving_v2.get_bounds(session, dataset)

    reducer = dataset_table.get_primary_reducer(session, dataset)
    if not reducer:
        return {"x_min": 0.0, "x_max": 0.0, "y_min": 0.0, "y_max": 0.0,
                "centroid_x": 0.0, "centroid_y": 0.0,
                "median_x": 0.0, "median_y": 0.0, "total": 0,
                "overview": [], "overview_clusters": [],
                "stream_key": "topic", "stream_max": None}

    # Clip the bounding box to mean ± 3σ (bounded by the actual data range) so
    # UMAP halo outliers don't inflate / distort the coordinate scale. This
    # mirrors the client's old getClippedBounds (3σ outlier removal) that the
    # pre-streaming render used, keeping the streamed map's shape and framing
    # consistent with the blocking-fetch render. The centroid stays the true
    # mean so it aligns with the /data centroid-distance sort (the first chunk
    # loads nearest the mean, and the client focuses there).
    result = session.query(
        func.min(ReducedObject.x).label("raw_x_min"),
        func.max(ReducedObject.x).label("raw_x_max"),
        func.min(ReducedObject.y).label("raw_y_min"),
        func.max(ReducedObject.y).label("raw_y_max"),
        func.avg(ReducedObject.x).label("avg_x"),
        func.avg(ReducedObject.y).label("avg_y"),
        func.stddev_pop(ReducedObject.x).label("std_x"),
        func.stddev_pop(ReducedObject.y).label("std_y"),
        func.count(ReducedObject.id).label("total"),
    ).filter(
        ReducedObject.dataset_id == dataset.id,
        ReducedObject.reducer_id == reducer.id,
    ).one()

    avg_x = float(result.avg_x or 0)
    avg_y = float(result.avg_y or 0)
    std_x = float(result.std_x or 0)
    std_y = float(result.std_y or 0)
    raw_x_min = float(result.raw_x_min or 0)
    raw_x_max = float(result.raw_x_max or 0)
    raw_y_min = float(result.raw_y_min or 0)
    raw_y_max = float(result.raw_y_max or 0)

    # Stream-order backfill policy. The backfill itself is a few statements
    # (see DatasetTable._bulk_write_stream_order), but for very large
    # datasets the read-permute-write cycle is still seconds of work — and
    # this endpoint is awaited during SSR, so it must never block long.
    t_backfill = time.time()
    missing = dataset_table.count_missing_stream_order(session, dataset, reducer)
    if missing == 0:
        stream_ready = True
    elif missing <= STREAM_ORDER_INLINE_BACKFILL_MAX:
        dataset_table.ensure_stream_order(session, dataset, reducer)
        stream_ready = True
    else:
        background_tasks.add_task(
            _backfill_stream_order_background, dataset.id, reducer.id
        )
        stream_ready = False
    backfill_ms = int((time.time() - t_backfill) * 1000)

    t_overview = time.time()
    overview, overview_clusters = dataset_table.build_overview(
        session, dataset, reducer, limit=1000, by_stream_order=stream_ready,
        with_clusters=True,
    )
    # Median centre for the client's initial framing (robust to the UMAP
    # halo, and it saves the client a sort per streamed chunk). Falls back
    # to the mean for an empty reducer.
    median_x, median_y = dataset_table.get_stream_center(session, dataset, reducer)
    # Highest stream_order the client may range over (keyset pagination —
    # see get_stream_page). Read AFTER the inline backfill above, which is
    # what makes it exist for a never-opened small dataset. None while the
    # backfill is still running in the background (id-ordered streaming).
    stream_max = None
    if stream_ready:
        stream_max = (
            session.query(func.max(ReducedObject.stream_order))
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .scalar()
        )
        stream_max = int(stream_max) if stream_max is not None else None
    logger.info(
        f"[bounds] slug={slug} total={int(result.total or 0)} missing={missing} "
        f"stream_ready={stream_ready} stream_max={stream_max} "
        f"backfill={backfill_ms}ms "
        f"overview={int((time.time() - t_overview) * 1000)}ms"
    )

    SIGMA = 3.0
    return {
        "x_min": max(avg_x - SIGMA * std_x, raw_x_min),
        "x_max": min(avg_x + SIGMA * std_x, raw_x_max),
        "y_min": max(avg_y - SIGMA * std_y, raw_y_min),
        "y_max": min(avg_y + SIGMA * std_y, raw_y_max),
        "centroid_x": avg_x,
        "centroid_y": avg_y,
        "median_x": median_x if median_x is not None else avg_x,
        "median_y": median_y if median_y is not None else avg_y,
        "total": int(result.total or 0),
        "overview": overview,
        "overview_clusters": overview_clusters,
        "stream_key": "topic" if stream_ready else "id",
        "stream_max": stream_max,
    }


def reduced_object_to_dict(obj: ReducedObject) -> dict:
    """Convert ReducedObject SQLAlchemy model to dictionary with all fields."""
    # Access sisters field - try multiple methods to ensure we get the value
    sisters_value = None
    try:
        # Method 1: Direct attribute access
        sisters_value = obj.sisters
    except AttributeError:
        try:
            # Method 2: getattr with default
            sisters_value = getattr(obj, 'sisters', None)
        except:
            pass

    # Method 3: Check __dict__ if still None (for debugging)
    if sisters_value is None and hasattr(obj, '__dict__'):
        # Check if it's in the instance dict (might be unloaded)
        if 'sisters' in obj.__dict__:
            sisters_value = obj.__dict__['sisters']

    return {
        "id": obj.id,
        "x": obj.x,
        "y": obj.y,
        "title": obj.title,
        "group": obj.group,
        "date": obj.date.isoformat() if obj.date else None,
        "cluster_topic": obj.cluster_topic,
        "cluster": obj.kmeans_cluster,
        "hdbscan_cluster": getattr(obj, 'hdbscan_cluster', None),
        "kmeans_cluster_topic": getattr(obj, 'kmeans_cluster_topic', None),
        "hdbscan_cluster_topic": getattr(obj, 'hdbscan_cluster_topic', None),
        "sisters": sisters_value,  # Use the value we retrieved
        "sister_points": obj.sister_points if obj.sister_points else [],
        "centroid_point": obj.centroid_point if obj.centroid_point else None,
        "dataset_id": obj.dataset_id,
        "object_id": obj.object_id,
        "reducer_id": obj.reducer_id,
    }


# FastAPI endpoint retrieves reduced data points for a dataset by slug
@app.get("/dataset/slug/{slug}/data")
def get_dataset_data_by_slug(
    slug: str,
    background_tasks: BackgroundTasks,
    addl: Annotated[list[int] | None, Query()] = None,
    sort: Optional[str] = Query(None, description="'stream' to page by stream_order for progressive loading"),
    key: Optional[str] = Query(None, description="Streaming order: 'topic' (stream_order) or 'id'. Clients echo /data/bounds' stream_key so pages stay consistent with the overview."),
    limit: Optional[int] = Query(None, description="Max rows to return"),
    offset: Optional[int] = Query(None, ge=0, description="Row offset for pagination"),
    after: Optional[int] = Query(None, ge=0, description="sort=stream only: keyset lower bound — return rows whose stream key (stream_order, or id when key='id') is > after. Ignores offset. Plan ranges from /data/bounds' stream_max."),
    until: Optional[int] = Query(None, ge=0, description="sort=stream only: keyset upper bound (inclusive) on the stream key, i.e. the page is key in (after, until]."),
    fields: Optional[str] = Query(None, description="sort=stream only: 'map' returns just the columns the map renders (drops sister_points / centroid_point)."),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    require_dataset_read_access(dataset, current_user)

    # v2-engine datasets serve from the promoted projection (Phase 3
    # compat layer) — same wire shape, zero client changes. addl overlays
    # need cross-dataset projection into one layout — not supported for v2
    # until Phase 5, so they're skipped loudly, never silently mis-plotted.
    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        rows = serving_v2.get_data(session, dataset, limit=limit, offset=offset or 0)
        if addl:
            rows += _v2_base_overlay_rows(session, dataset, addl, current_user)
        return rows

    reducer = dataset_table.get_primary_reducer(session, dataset)

    # Progressive-load fast path: indexed pagination. No addl datasets are
    # combined during progressive load, so this path is only for the
    # single-dataset streaming case. This endpoint never runs the
    # stream_order backfill inline (it used to, which meant the first chunk
    # of a never-opened dataset could block for the whole backfill): if the
    # backfill isn't complete, pages fall back to primary-key order — still
    # deterministic and disjoint across chunks — and the backfill is
    # scheduled in the background for the next session.
    if sort == "stream" and not addl:
        if not reducer:
            return []
        t_page = time.time()
        missing = dataset_table.count_missing_stream_order(session, dataset, reducer)
        use_stream_order = missing == 0 and key != "id"
        if missing and not offset and not after:
            # Schedule the backfill once per streaming session (first chunk
            # only) — every chunk re-scheduling it would pile dozens of
            # no-op tasks onto the background threadpool.
            background_tasks.add_task(
                _backfill_stream_order_background, dataset.id, reducer.id
            )
        if fields == "map":
            # PostgreSQL builds the page document itself (json_agg); only
            # other dialects take the Python rows path.
            page_json = dataset_table.get_stream_page_map_json(
                session, dataset, reducer, limit=limit, offset=offset or 0,
                by_stream_order=use_stream_order, after=after, until=until,
            )
            if page_json is not None:
                page_ms = int((time.time() - t_page) * 1000)
                if (not offset and not after) or page_ms > 250:
                    where = (
                        f"after={after} until={until}" if after is not None
                        else f"offset={offset or 0}"
                    )
                    logger.info(
                        f"[stream] slug={slug} {where} bytes={len(page_json)} "
                        f"order={'stream_order' if use_stream_order else 'id'} "
                        f"fields=map(pg-json) {page_ms}ms"
                    )
                return Response(content=page_json, media_type="application/json")
            payload = dataset_table.get_stream_page_map_rows(
                session, dataset, reducer, limit=limit, offset=offset or 0,
                by_stream_order=use_stream_order, after=after, until=until,
            )
        else:
            rows = dataset_table.get_stream_page(
                session, dataset, reducer, limit=limit, offset=offset or 0,
                by_stream_order=use_stream_order, after=after, until=until,
            )
            payload = [reduced_object_to_dict(obj) for obj in rows]
        # Log the first chunk always plus any slow chunk — enough to see
        # per-page DB cost without a log line per chunk on huge datasets.
        page_ms = int((time.time() - t_page) * 1000)
        first_page = not offset and not after
        if first_page or page_ms > 250:
            where = (
                f"after={after} until={until}" if after is not None
                else f"offset={offset or 0}"
            )
            logger.info(
                f"[stream] slug={slug} {where} rows={len(payload)} "
                f"order={'stream_order' if use_stream_order else 'id'} "
                f"fields={fields or 'all'} {page_ms}ms"
            )
        return compact_json_response(payload)

    all_reduced_objects = dataset_table.get_all_reduced_objects(session, dataset, reducer)
    v2_overlay_rows: list = []

    if addl:
        for addl_dataset_id in addl:
            addl_dataset = dataset_table.get_record_by_id(session, addl_dataset_id)
            require_dataset_read_access(addl_dataset, current_user)

            if serving_v2.is_v2_dataset(addl_dataset):
                # A v2 overlay has no legacy objects to materialize; its
                # item vectors go through this reducer's model instead.
                v2_overlay_rows += _legacy_base_v2_overlay_rows(
                    session, dataset, reducer, addl_dataset
                )
                continue

            # Shared with GET /dataset/{id}/convergence: fetch the overlay's
            # points in this reducer's space, lazily materializing them via
            # load_from_reducer on first use.
            from convergence import ensure_overlay_reduced_objects

            all_reduced_objects += ensure_overlay_reduced_objects(
                session, addl_dataset, reducer
            )

    result = [reduced_object_to_dict(obj) for obj in all_reduced_objects] + v2_overlay_rows

    start = offset or 0
    if limit is not None:
        result = result[start : start + limit]
    elif start:
        result = result[start:]

    return result


# FastAPI endpoint returns the ID of the primary reducer associated with the dataset
@app.get("/dataset/{id}/reducer")
def get_dataset_reducer(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    reducer = dataset_table.get_primary_reducer(session, dataset)

    return reducer.id


@app.get("/dataset/{id}/settings")
def get_dataset_settings(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    # Owner-only: settings may carry per-user provider API keys (ADR-056).
    require_dataset_owner(dataset, current_user)
    return {"settings": dataset.settings or {"rerun_umap_on_new_files": False}}


@app.patch(
    "/dataset/{id}/settings",
    tags=["datasets"],
    summary="Update dataset settings",
    description=(
        "JSON body merges into `dataset.settings`. Supported keys "
        "include `clustering_method` ('kmeans'|'hdbscan'), "
        "`topic_mode` ('bottom_up'|'top_down'), "
        "`rerun_umap_on_new_files` (bool), `timeline_field` (name of the "
        "metadata column the map's timeline slider is mapped to; null or "
        "'' resets to the built-in parsed date — ADR-075), "
        "`default_color_by` ('cluster', 'group' or a metadata column: the "
        "legend colouring the map opens on for every viewer; null or '' "
        "resets to the built-in default — ADR-079), and per-source "
        "overrides. Owner-only."
    ),
)
def update_dataset_settings(
    id: int,
    body: dict,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_owner(dataset, current_user)
    # Merge into a NEW dict rather than mutating dataset.settings in place.
    # dataset.settings is a plain JSON column (not MutableDict), so an
    # in-place mutation followed by reassigning the *same* object identity is
    # not registered by SQLAlchemy's attribute history — session.commit()
    # would emit no UPDATE and the merge would be silently dropped. That is
    # how explicit per-dataset overrides (embedding_provider, embedding_model,
    # image_embedding_method, …) were being lost: a dataset created with a
    # non-empty settings seed aliased that dict here, so the PATCH never
    # persisted. A fresh dict is a new identity; flag_modified is
    # belt-and-suspenders to guarantee the column is marked dirty.
    if "timeline_field" in body:
        # ADR-075: run the value through the canonical schema so what we
        # persist is exactly what PipelineSettings would accept (stripped;
        # '' / whitespace → None). None is a legitimate value — "reset to
        # the built-in date" — and is merged as null, not dropped.
        from pydantic import ValidationError

        try:
            normalized_timeline_field = PipelineSettings(
                timeline_field=body["timeline_field"]
            ).timeline_field
        except ValidationError as exc:
            errors = exc.errors()
            msg = errors[0].get("msg", str(exc)) if errors else str(exc)
            raise HTTPException(
                status_code=422, detail=f"Invalid timeline_field: {msg}"
            )
        except (TypeError, ValueError) as exc:
            # pydantic v2 lets a TypeError raised by a before-validator
            # propagate un-wrapped (only ValueError becomes ValidationError).
            raise HTTPException(
                status_code=422, detail=f"Invalid timeline_field: {exc}"
            )
        body = {**body, "timeline_field": normalized_timeline_field}
    if "default_color_by" in body:
        # ADR-079: the colouring every viewer opens the map on. Same
        # contract as timeline_field — normalised through the canonical
        # schema, '' / whitespace → None ("back to the built-in default"),
        # and None is MERGED as null so the owner can reset it.
        from pydantic import ValidationError

        try:
            normalized_default_color_by = PipelineSettings(
                default_color_by=body["default_color_by"]
            ).default_color_by
        except ValidationError as exc:
            errors = exc.errors()
            msg = errors[0].get("msg", str(exc)) if errors else str(exc)
            raise HTTPException(
                status_code=422, detail=f"Invalid default_color_by: {msg}"
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid default_color_by: {exc}"
            )
        body = {**body, "default_color_by": normalized_default_color_by}
    current_settings = dict(dataset.settings or {})
    current_settings.update(body)
    if "embedding_provider" in body or "embedding_model" in body:
        # The pair is decided by the shared resolver and recorded as a pair
        # (null both to take the deployment default). This is the recovery
        # path for a dataset whose space was declared under a bad pair and
        # has embedded nothing yet; a space that already holds vectors
        # cannot change model.
        from shared.ai_client.settings import EmbeddingConfigError, resolve_embedding_space
        from shared.database.v2.models import EmbeddingSpace

        try:
            provider, model = resolve_embedding_space(
                current_settings, origin=f"dataset {id}'s settings"
            )
        except EmbeddingConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        space = (
            session.query(EmbeddingSpace)
            .filter(EmbeddingSpace.dataset_id == id, EmbeddingSpace.is_primary.is_(True))
            .first()
        )
        if space is not None and space.dims and (space.provider, space.model) != (provider, model):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Dataset {id} already holds embeddings from "
                    f"{space.provider}/{space.model}; its embedding model cannot "
                    f"change. Create a new dataset to embed with {provider}/{model}."
                ),
            )
        current_settings["embedding_provider"] = provider
        current_settings["embedding_model"] = model
    dataset_table.update_record(session, dataset, settings=current_settings)
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(dataset, "settings")
    session.commit()
    return {"settings": current_settings}


class VisibilityUpdate(BaseModel):
    public: bool


@app.patch(
    "/dataset/{id}/visibility",
    tags=["datasets"],
    summary="Toggle dataset public/private visibility",
    description=(
        "Sets `dataset.public`. Only an admin may make a dataset public; "
        "the owner or an admin may make it private. "
        "Body: `{\"public\": true|false}`."
    ),
)
def update_dataset_visibility(
    id: int,
    body: VisibilityUpdate,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    if not can_set_dataset_visibility(current_user, dataset, body.public):
        raise HTTPException(
            status_code=403,
            detail=(
                "Only an admin can make a dataset public"
                if body.public
                else "Only the dataset owner or an admin can make it private"
            ),
        )

    dataset_table.update_record(session, dataset, public=body.public)
    session.commit()
    return {"id": dataset.id, "public": dataset.public}


class NameUpdate(BaseModel):
    name: str


# Hard cap on a display name. The column is unbounded VARCHAR, but the tile,
# the top nav and the page <title> all render it, so keep it human-sized.
DATASET_NAME_MAX_LENGTH = 255


@app.patch(
    "/dataset/{id}/name",
    tags=["datasets"],
    summary="Rename a dataset",
    description=(
        "Sets the dataset's display name. Only the dataset owner may "
        "rename. Body: `{\"name\": \"...\"}` — trimmed, non-empty, at "
        "most 255 characters. The slug (and therefore the dataset URL) "
        "never changes; every surface that shows the name reads it from "
        "the dataset record, so the new name appears everywhere on the "
        "next load."
    ),
)
def update_dataset_name(
    id: int,
    body: NameUpdate,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_owner(dataset, current_user)

    name = " ".join(body.name.split())  # trim + collapse internal runs
    if not name:
        raise HTTPException(status_code=422, detail="Dataset name cannot be empty")
    if len(name) > DATASET_NAME_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"Dataset name must be at most {DATASET_NAME_MAX_LENGTH} characters",
        )

    if name != dataset.name:
        dataset_table.update_record(session, dataset, name=name)
        session.commit()
    return {"id": dataset.id, "name": dataset.name, "slug": dataset.slug}


@app.post(
    "/dataset/{id}/reprocess",
    tags=["datasets"],
    summary="Re-run the processing pipeline",
    description=(
        "Triggers re-embedding + re-clustering. Use after settings "
        "changes (e.g. switching clustering_method) or when adding "
        "items via the live-source flow if you want a full refit "
        "instead of an incremental UMAP transform."
    ),
)
def reprocess_dataset(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Trigger reprocessing of a dataset with its current settings.

    Resets the dataset status to 'pending' so the processing server picks it up.
    """
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_owner(dataset, current_user)

    if dataset.status == "processing":
        raise HTTPException(status_code=409, detail="Dataset is already processing")

    # v2-engine datasets never enter the legacy pending poller (it skips
    # them) — flipping them to 'pending' would strand them forever. Their
    # reprocess routes through the job queue instead, and doubles as the
    # RECOVERY path for status='error' (failed jobs are terminal; force
    # re-enqueue creates fresh rows).
    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        from shared.ingest import ensure_primary_space
        from shared.jobs import enqueue as enqueue_job

        if dataset.data_type == "live_folder":
            dataset_table.update_record(session, dataset, status="processing")
            session.commit()
            job = enqueue_job(
                session,
                "source_sync",
                dataset_id=dataset.id,
                # manual=True: reprocess is the documented pause override
                # (ADR-059) — the sync step honors it even when
                # sync_paused is set.
                # full_state=True: reprocess re-reads the WHOLE source, not
                # the delta since the last sync token — content hashes keep
                # unchanged files a no-op, while files an earlier release
                # of the file lane skipped (PDFs, Office documents) and
                # per-file metadata it never recorded reach the dataset.
                payload={"dataset_id": dataset.id, "manual": True, "full_state": True},
                key_inputs={"dataset_id": dataset.id, "kind": "source_sync"},
                force=True,
            )
            if not getattr(job, "_newly_enqueued", False) and job.state == "queued":
                # Collapsed into a pending auto-sync: carry the manual
                # override (and the full re-read) onto it so a paused
                # dataset still syncs.
                current = job.payload or {}
                if not (current.get("manual") and current.get("full_state")):
                    job.payload = {**current, "manual": True, "full_state": True}
                    session.commit()
            return {
                "status": "ok",
                "message": f"Dataset {id} sync enqueued (v2 engine)",
            }

        # CSV-backed v2 dataset. With retained raw batches (Phase 4), run a
        # TRUE re-ingest: replay the batches through the diff engine and
        # force-heal items whose derived rows were lost; the job's own
        # follow-up scheduling refits/places the layout and finalize flips
        # status back to complete.
        from shared.database.v2.models import Source as V2SourceRow

        v2_source = (
            session.query(V2SourceRow)
            .filter(V2SourceRow.dataset_id == dataset.id)
            .order_by(V2SourceRow.id)
            .first()
        )

        # Generate-sourced dataset (ADR-073): recovery = RE-COLLECT, not a
        # batch replay — a failed first collection has no retained batches
        # and would otherwise fall to the refit path, which "completes" an
        # empty dataset. The one-in-flight key collapses into any active
        # collect job.
        if v2_source is not None and v2_source.adapter_type == "generate":
            dataset_table.update_record(session, dataset, status="processing")
            # A cancel belongs to the run it was issued against; a
            # re-collection starts clean (the builder honours, never
            # consumes, the flag at run entry).
            gen_conv_id = (v2_source.config or {}).get("conversation_id")
            if gen_conv_id is not None:
                from shared.database.v2.models import GenerationConversation

                session.query(GenerationConversation).filter(
                    GenerationConversation.id == gen_conv_id
                ).update({"cancel_requested": False}, synchronize_session=False)
            session.commit()
            enqueue_job(
                session,
                "generate_collect",
                dataset_id=dataset.id,
                payload={
                    "dataset_id": dataset.id,
                    "conversation_id": (v2_source.config or {}).get(
                        "conversation_id"
                    ),
                },
                key_inputs={"dataset_id": dataset.id, "kind": "generate_collect"},
                force=True,
            )
            return {
                "status": "ok",
                "message": f"Dataset {id} re-collection enqueued (v2 engine)",
            }

        if v2_source is not None and (v2_source.config or {}).get("raw_batches"):
            dataset_table.update_record(session, dataset, status="updating")
            session.commit()
            enqueue_job(
                session,
                "reingest",
                dataset_id=dataset.id,
                payload={
                    "dataset_id": dataset.id,
                    "dataset_status": "updating",
                    "dataset_settings": dataset.settings or {},
                    # Reprocess regenerates the analysis plane too: a new
                    # promoted layout and every selected producer's labels.
                    "rebuild_analysis": True,
                },
                key_inputs={"dataset_id": dataset.id, "kind": "reingest"},
                force=True,
            )
            return {
                "status": "ok",
                "message": f"Dataset {id} re-ingest enqueued (v2 engine)",
            }

        # No retained batches (pre-retention dataset, or retention failed at
        # upload time): rebuild the analysis plane from the stored
        # embeddings — a new promoted layout generation and every selected
        # producer's labels — and let finalize wait for it.
        from shared.ingest.engine import schedule_analysis_rebuild

        space = ensure_primary_space(
            session, dataset.id, dataset.settings or {}, heal_unfrozen=True
        )
        dataset_table.update_record(session, dataset, status="updating")
        session.commit()
        label = f"reprocess-{int(time.time())}"
        analysis_jobs = schedule_analysis_rebuild(
            session, dataset.id, space.id, dataset.settings or {}, [], label
        )
        enqueue_job(
            session,
            "finalize_ingest",
            dataset_id=dataset.id,
            payload={"dataset_id": dataset.id, "batch": label},
            key_inputs={"dataset_id": dataset.id, "batch": label},
            depends_on=analysis_jobs,
            force=True,
        )
        return {
            "status": "ok",
            "message": f"Dataset {id} analysis rebuild enqueued (v2 engine)",
        }

    # Set status to pending so processing server picks it up
    dataset_table.update_record(session, dataset, status="pending")
    session.commit()

    return {"status": "ok", "message": f"Dataset {id} queued for reprocessing"}


@app.get("/dataset/{id}/cluster-labels")
def get_cluster_labels(
    id: int,
    method: str = None,
    level: int = None,
    reducer_id: int | None = Query(None),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Get hierarchical cluster labels for a dataset.

    With ``reducer_id``: returns labels scoped to that variant reducer only.
    Without it: returns labels scoped to the primary reducer (rows with
    reducer_id IS NULL — the legacy/default scope).
    """
    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)
    import serving_v2

    if serving_v2.is_v2_dataset(dataset) and reducer_id is None:
        # v2 clusters are the topic set's membership (ADR-072). A
        # reducer_id scope names a concept-projection variant, whose labels
        # live in cluster_label (wire member ids) like the legacy ones —
        # served by the query below.
        labels = serving_v2.get_cluster_labels(session, dataset, method=method)
        if level is not None:
            labels = [l for l in labels if l["hierarchy_level"] == level]
        return labels
    from shared.database import ClusterLabel
    query = session.query(ClusterLabel).filter(ClusterLabel.dataset_id == id)
    if method:
        query = query.filter(ClusterLabel.clustering_method == method)
    if level is not None:
        query = query.filter(ClusterLabel.hierarchy_level == level)
    if reducer_id is not None:
        query = query.filter(ClusterLabel.reducer_id == reducer_id)
    else:
        query = query.filter(ClusterLabel.reducer_id.is_(None))
    labels = query.order_by(ClusterLabel.hierarchy_level, ClusterLabel.cluster_id).all()
    return [
        {
            "id": l.id,
            "clustering_method": l.clustering_method,
            "hierarchy_level": l.hierarchy_level,
            "cluster_id": l.cluster_id,
            "parent_label_id": l.parent_label_id,
            "label": l.label,
            "member_count": l.member_count,
            "centroid_x": l.centroid_x,
            "centroid_y": l.centroid_y,
            "member_object_ids": l.member_object_ids,
        }
        for l in labels
    ]


# ─────────────────────────────────────────────────────────────────────────
#  Concept Projections (Latent Manipulation) — see docs/spec-latent-manipulation.md
# ─────────────────────────────────────────────────────────────────────────


def _serialize_concept(c: ConceptProjection) -> dict:
    return {
        "id": c.id,
        "dataset_id": c.dataset_id,
        "name": c.name,
        "description": c.description,
        "source": c.source,
        "status": c.status,
        "error_message": c.error_message,
        "embedding_model": c.embedding_model,
        "exemplar_spec": c.exemplar_spec,
        "procrustes_transform": c.procrustes_transform,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "created_by": c.created_by,
    }


class ConceptCreateBody(BaseModel):
    name: str
    description: str
    k_values: Optional[List[float]] = None


@app.get("/dataset/{id}/concepts")
def list_concepts(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """List concept projections for a dataset (oldest first)."""
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    rows = ConceptProjectionTable().get_by_dataset(session, id)
    return [_serialize_concept(c) for c in rows]


@app.post("/dataset/{id}/concepts", status_code=status.HTTP_201_CREATED)
def create_concept(
    id: int,
    body: ConceptCreateBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Create a user-defined concept. Returns 409 on embedding-model mismatch.

    The actual projection job runs asynchronously in the processing server;
    this endpoint just persists a pending row.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if str(current_user.id) != dataset.owner_id:
        raise HTTPException(status_code=403, detail="Only the dataset owner can create concepts")

    name = (body.name or "").strip()
    description = (body.description or "").strip()
    if not name or not description:
        raise HTTPException(status_code=400, detail="name and description are required")

    import serving_v2

    snapshot_model = ((dataset.settings or {}).get("embedding_model") or "").strip()
    if serving_v2.is_v2_dataset(dataset):
        # A v2 dataset embeds the concept description in its FROZEN space
        # (the job never calls the deployment's current model), so the only
        # precondition is that the space exists.
        space = serving_v2._primary_space(session, dataset.id)
        if space is None or not space.dims:
            raise HTTPException(
                status_code=409,
                detail="This dataset has no frozen embedding space yet; wait for processing to finish.",
            )
        current_model = (space.model or "").strip()
    else:
        current_model = (get_embedding_model() or "").strip()
    # Strict model-match enforcement (spec §"Strict Model-Match Enforcement").
    if not serving_v2.is_v2_dataset(dataset) and snapshot_model and current_model and snapshot_model != current_model:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot create concept for dataset {dataset.name!r}. "
                f"Dataset was processed with embedding model {snapshot_model!r} "
                f"but current homescreen setting is {current_model!r}. "
                "Switch your homescreen embedding model back, or reprocess the dataset."
            ),
        )

    # Reject duplicate name on the same dataset (the DB unique constraint
    # would catch this anyway, but a clean 400 is friendlier).
    existing = ConceptProjectionTable().get_by_dataset_and_name(session, id, name)
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"A concept named {name!r} already exists for this dataset",
        )

    exemplar_spec: dict = {
        "mode": "real_item_centroid",
        "description": description,
    }
    if body.k_values:
        exemplar_spec["k_values"] = [float(k) for k in body.k_values]

    concept = ConceptProjection(
        dataset_id=id,
        name=name,
        description=description,
        direction_vector=[],  # filled in by the job after derive_direction
        exemplar_spec=exemplar_spec,
        procrustes_transform=None,
        source="user_defined",
        status="pending",
        error_message=None,
        embedding_model=current_model or snapshot_model or "",
        created_by=str(current_user.id),
    )
    session.add(concept)
    session.commit()
    session.refresh(concept)
    return _serialize_concept(concept)


@app.delete("/dataset/{id}/concepts/{concept_id}")
def delete_concept(
    id: int,
    concept_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Delete a concept and all its variants, reducers, and cluster labels."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if str(current_user.id) != dataset.owner_id:
        raise HTTPException(status_code=403, detail="Only the dataset owner can delete concepts")

    concept = (
        session.query(ConceptProjection)
        .filter(ConceptProjection.id == concept_id, ConceptProjection.dataset_id == id)
        .first()
    )
    if not concept:
        raise HTTPException(status_code=404, detail="Concept not found")

    # Collect variant reducer ids before cascade deletes the variant rows.
    variant_reducer_ids = [
        v.reducer_id for v in
        ConceptProjectionVariantTable().get_for_concept(session, concept.id)
    ]

    # Delete the concept (cascades to variants).
    session.delete(concept)
    session.flush()

    # Now wipe the variant reducers + their reduced_objects + cluster_labels.
    if variant_reducer_ids:
        from shared.database import ClusterLabel
        from shared.analysis import concepts_v2

        # A v2 dataset's variants are projection rows (phase N).
        concepts_v2.delete_variant_projections(session, id, variant_reducer_ids)
        session.query(ClusterLabel).filter(
            ClusterLabel.reducer_id.in_(variant_reducer_ids)
        ).delete(synchronize_session=False)
        session.query(ReducedObject).filter(
            ReducedObject.reducer_id.in_(variant_reducer_ids)
        ).delete(synchronize_session=False)
        session.execute(
            reducer_association_table.delete().where(
                reducer_association_table.c.reducer_id.in_(variant_reducer_ids)
            )
        )
        session.query(Reducer).filter(
            Reducer.id.in_(variant_reducer_ids)
        ).delete(synchronize_session=False)

    session.commit()
    return {"ok": True, "deleted_variants": len(variant_reducer_ids)}


@app.get("/dataset/{id}/concepts/{concept_id}/variants")
def list_concept_variants(
    id: int,
    concept_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """List variants `(k, reducer_id)` for a concept, ordered by k ascending."""
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    concept = (
        session.query(ConceptProjection)
        .filter(ConceptProjection.id == concept_id, ConceptProjection.dataset_id == id)
        .first()
    )
    if not concept:
        raise HTTPException(status_code=404, detail="Concept not found")

    variants = ConceptProjectionVariantTable().get_for_concept(session, concept.id)
    return [
        {
            "id": v.id,
            "concept_projection_id": v.concept_projection_id,
            "k": v.k,
            "reducer_id": v.reducer_id,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in variants
    ]


@app.get("/dataset/{id}/concepts/{concept_id}/progress")
def get_concept_progress(
    id: int,
    concept_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Return the concept's current status, error message (if any), and
    completed-variant count. Real-time step updates are streamed over the
    processing-server WebSocket; this endpoint is a polling fallback."""
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    concept = (
        session.query(ConceptProjection)
        .filter(ConceptProjection.id == concept_id, ConceptProjection.dataset_id == id)
        .first()
    )
    if not concept:
        raise HTTPException(status_code=404, detail="Concept not found")

    variant_count = (
        session.query(ConceptProjectionVariant)
        .filter(ConceptProjectionVariant.concept_projection_id == concept.id)
        .count()
    )
    return {
        "id": concept.id,
        "status": concept.status,
        "error_message": concept.error_message,
        "variant_count": variant_count,
    }


@app.get("/dataset/{id}/concepts/{concept_id}/similarities")
def get_concept_similarities(
    id: int,
    concept_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Return the cosine similarity between each object's embedding and the
    concept's direction vector. Used by the client to color points by
    alignment with the concept axis (analogous to the latent-manipulator
    prototype's "show direction" toggle).

    Response: ``[{"object_id": int, "similarity": float}, ...]``
    """
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    concept = (
        session.query(ConceptProjection)
        .filter(ConceptProjection.id == concept_id, ConceptProjection.dataset_id == id)
        .first()
    )
    if not concept:
        raise HTTPException(status_code=404, detail="Concept not found")
    if concept.status != "ready":
        raise HTTPException(
            status_code=409,
            detail=f"Concept is not ready (status={concept.status!r}); "
                   "wait for the projection job to complete.",
        )

    direction = concept.direction_vector or []
    if not direction:
        raise HTTPException(
            status_code=500,
            detail="Concept has no direction vector — projection job did not complete normally.",
        )
    direction_arr = np.asarray(direction, dtype=float).ravel()
    dnorm = float(np.linalg.norm(direction_arr))
    if dnorm < 1e-12:
        raise HTTPException(
            status_code=500, detail="Concept direction vector has zero norm.",
        )
    direction_unit = direction_arr / dnorm

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        # v2: item vectors from the frozen primary space, keyed by wire id.
        space = serving_v2._primary_space(session, id)
        if space is None:
            return []
        rows = [
            (serving_v2.to_wire_id(item.id), vector)
            for item, vector in serving_v2._iter_item_vectors(session, id, space.id)
        ]
    else:
        # Pull (id, embedding) for every object; compute cosine sim to direction.
        rows = (
            session.query(Object.id, Object.embedding)
            .filter(Object.dataset_id == id)
            .all()
        )

    out = []
    for oid, emb in rows:
        if emb is None:
            continue
        emb_arr = np.asarray(emb if isinstance(emb, list) else json.loads(emb), dtype=float).ravel()
        if emb_arr.size != direction_unit.size:
            continue
        enorm = float(np.linalg.norm(emb_arr))
        if enorm < 1e-12:
            continue
        sim = float(np.dot(emb_arr, direction_unit) / enorm)
        out.append({"object_id": int(oid), "similarity": sim})
    return out


# FastAPI endpoint retrieves data for a specific object (document) by its ID
@app.get("/object/{object_id}")
def get_object_data(
    object_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    # v2 items live above the id offset (Phase 3 compat bridge).
    import serving_v2

    if serving_v2.is_v2_wire_id(object_id):
        detail = serving_v2.get_object_detail(session, object_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Object not found")
        payload, v2_dataset_id = detail
        v2_dataset = DatasetTable().get_record_by_id(session, v2_dataset_id)
        require_dataset_read_access(v2_dataset, current_user)
        return payload

    object_table = ObjectTable()
    obj = object_table.get_object_by_id_short(session, object_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Object not found")

    dataset_table = DatasetTable()
    dataset_id = getattr(obj, "dataset_id", None)
    if dataset_id is None:
        raise HTTPException(status_code=500, detail="Object missing datasetId")

    dataset = dataset_table.get_record_by_id(session, dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    # Only check for user credentials if the dataset is not public
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset object"
            )

    keys = ["id", "title", "text", "link", "image", "group", "datasetId"]
    result = dict(zip(keys, (getattr(obj, key, None) for key in keys)))
    # A folder dataset ingested before ADR-083 links its files straight into
    # the bucket, which is private now: hand the browser the API path.
    result["link"] = normalize_object_link(result.get("link"))

    # Resolve thumbnail URL: use the object's own image if set (primary chunks
    # get their image updated during thumbnail generation), otherwise find the
    # primary sibling's thumbnail (chunks of the same file share a title).
    if obj.image:
        result["thumbnail_url"] = obj.image
    else:
        primary_image = session.execute(
            select(Object.image)
            .where(Object.title == obj.title)
            .where(Object.dataset_id == dataset_id)
            .where(Object.image.isnot(None))
            .order_by(Object.id)
            .limit(1)
        ).scalar_one_or_none()
        result["thumbnail_url"] = primary_image or f"/dataset/{dataset.slug}/thumbnail/{obj.id}.png"

    return result


@app.get("/dataset/{id}/object-embeddings")
def get_object_embeddings(
    id: int,
    object_ids: str = Query(..., description="Comma-separated object IDs"),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(status_code=401, detail="Unauthorized")

    ids = [int(x) for x in object_ids.split(",") if x.strip()]
    if not ids:
        return []

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        return serving_v2.get_item_embeddings(session, dataset.id, ids)

    object_table = ObjectTable()
    rows = object_table.get_embeddings_by_ids(session, ids)
    return [{"object_id": row.id, "embedding": row.embedding} for row in rows]


def _serialize_reduced_topics(session: Session, dataset, reducer):
    """Reduced topics + the parent topic's extraction_method.

    The client filters labels by the active labelling mode (top_down /
    bottom_up); without the tag it must render the union, which mixes
    UMAP-transformed bottom-up labels into the top-down view (and vice
    versa). extraction_method is None for pre-migration legacy rows —
    the client treats those as matching either mode.
    """
    rows = (
        session.query(ReducedTopic, Topic.extraction_method)
        .outerjoin(Topic, ReducedTopic.topic_id == Topic.id)
        .filter(ReducedTopic.dataset == dataset)
        .filter(ReducedTopic.reducer == reducer)
        .all()
    )
    return [
        {
            "id": rt.id,
            "x": rt.x,
            "y": rt.y,
            "text": rt.text,
            "ranking": rt.ranking,
            "start": rt.start,
            "end": rt.end,
            "dataset_id": rt.dataset_id,
            "topic_id": rt.topic_id,
            "reducer_id": rt.reducer_id,
            "extraction_method": extraction_method,
        }
        for rt, extraction_method in rows
    ]


# FastAPI endpoint retrieves the reduced topics for a specific dataset by its ID
@app.get("/dataset/{id}/topics")
def get_dataset_topics(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        return serving_v2.get_topics(session, dataset)

    reducer = dataset_table.get_primary_reducer(session, dataset)

    return _serialize_reduced_topics(session, dataset, reducer)


# FastAPI endpoint retrieves the reduced topics for a specific dataset by its slug
@app.get("/dataset/slug/{slug}/topics")
def get_dataset_topics_by_slug(
    slug: str,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if serving_v2.is_v2_dataset(dataset):
        # Phase 5: the unified topic system serves the legacy wire shape
        # (leaf topics of each producer's latest ready set).
        return serving_v2.get_topics(session, dataset)

    reducer = dataset_table.get_primary_reducer(session, dataset)
    return _serialize_reduced_topics(session, dataset, reducer)


@app.get("/v2/dataset/{id}/topics/tree")
def get_v2_topic_tree(
    id: int,
    producer: str = Query("bottom_up", description="bottom_up | top_down | user"),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """The persisted depth tree (spec §7.5): complete, stable, per-producer.
    The client maps zoom bands to levels (D24)."""
    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if not serving_v2.is_v2_dataset(dataset):
        raise HTTPException(
            status_code=400, detail="Topic tree requires a v2-engine dataset"
        )
    if producer not in ("bottom_up", "top_down", "user"):
        raise HTTPException(status_code=422, detail="Unknown producer")
    return serving_v2.get_topic_tree(session, dataset, producer)


@app.get("/v2/topics/search")
def search_topics_across_datasets(
    q: str = Query(..., min_length=2, max_length=200,
                   description="Topic text to search for"),
    include_public: bool = Query(
        False,
        description="Also search public datasets you don't own (D31: "
                    "own-datasets is the default mental model)",
    ),
    limit: int = Query(50, ge=1, le=200),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Cross-dataset track X0 (D19 rider, decisions D29–D33): federated
    topic search — "which of my datasets talk about X?".

    Text-tier only (the T3 universal floor: text transfers across
    datasets; vectors don't). Searches canonical topic text + aliases in
    every readable dataset: v2 datasets via the unified topic system
    (latest ready set per producer), legacy datasets via their topic
    table (tagged by engine — the federation floor spans real datasets
    until the P4 migration completes). ACL: only datasets the caller
    could read directly; nothing is counted before the filter."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    from sqlalchemy import func as sa_func, or_ as sa_or

    import serving_v2
    from shared.database.v2.models import TopicNode, TopicSet

    if include_public:
        acl = sa_or(
            Dataset.owner_id == str(current_user.id),
            Dataset.public.is_(True),
        )
    else:
        acl = Dataset.owner_id == str(current_user.id)
    readable = session.query(Dataset).filter(acl).all()
    by_id = {d.id: d for d in readable}
    v2_ids = [d.id for d in readable if serving_v2.is_v2_dataset(d)]
    legacy_ids = [d.id for d in readable if not serving_v2.is_v2_dataset(d)]

    pattern = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    grouped: dict = {}

    def _bucket(dataset):
        return grouped.setdefault(
            dataset.id,
            {
                "dataset_id": dataset.id,
                "slug": dataset.slug,
                "name": dataset.name,
                "engine": "v2" if serving_v2.is_v2_dataset(dataset) else "legacy",
                "topics": [],
            },
        )

    if v2_ids:
        # Latest ready set per (dataset, producer); retired generations
        # never leak into search.
        sets = (
            session.query(TopicSet)
            .filter(TopicSet.dataset_id.in_(v2_ids), TopicSet.state == "ready")
            .order_by(TopicSet.id.desc())
            .all()
        )
        latest = {}
        for ts in sets:
            latest.setdefault((ts.dataset_id, ts.producer), ts)
        set_to_meta = {ts.id: ts for ts in latest.values()}
        if set_to_meta:
            nodes = (
                session.query(TopicNode)
                .filter(
                    TopicNode.topic_set_id.in_(list(set_to_meta)),
                    TopicNode.level == 0,
                    sa_or(
                        TopicNode.canonical_text.ilike(pattern, escape="\\"),
                        sa_func.coalesce(
                            sa_func.array_to_string(TopicNode.aliases, "\x1f"),
                            "",
                        ).ilike(pattern, escape="\\"),
                    ),
                )
                .order_by(
                    TopicNode.member_count.desc(), TopicNode.canonical_text
                )
                .limit(limit)
                .all()
            )
            for node in nodes:
                ts = set_to_meta[node.topic_set_id]
                _bucket(by_id[ts.dataset_id])["topics"].append({
                    "id": serving_v2.to_wire_id(node.id),
                    "text": node.canonical_text,
                    "aliases": list(node.aliases or []),
                    "producer": ts.producer,
                    "member_count": node.member_count,
                    "rank": node.rank,
                })

    if legacy_ids:
        legacy_rows = (
            session.query(Topic)
            .filter(
                Topic.dataset_id.in_(legacy_ids),
                Topic.text.ilike(pattern, escape="\\"),
            )
            .order_by(Topic.text)
            .limit(limit)
            .all()
        )
        for t in legacy_rows:
            _bucket(by_id[t.dataset_id])["topics"].append({
                "id": t.id,
                "text": t.text,
                "aliases": [],
                "producer": t.extraction_method,
                "member_count": None,
                "rank": None,
            })

    datasets = sorted(
        grouped.values(),
        key=lambda d: -sum(t["member_count"] or 0 for t in d["topics"]),
    )
    return {
        "query": q,
        "include_public": include_public,
        "datasets": datasets,
        "total_topics": sum(len(d["topics"]) for d in datasets),
    }


@app.get("/v2/dataset/{id}/projections")
def list_v2_projections(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Layout generations (spec §5.2): promoted + ready coexist; drift
    metrics travel with each so owners can judge a refit before switching."""
    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if not serving_v2.is_v2_dataset(dataset):
        raise HTTPException(
            status_code=400, detail="Generations require a v2-engine dataset"
        )
    from shared.database.v2.models import Projection as V2Projection

    return [
        {
            "id": p.id,
            "generation": p.generation,
            "state": p.state,
            "method": p.method,
            "unit_type": p.unit_type,
            "aligned_to": p.aligned_to,
            "drift": p.drift,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "promoted_at": p.promoted_at.isoformat() if p.promoted_at else None,
        }
        for p in session.query(V2Projection)
        .filter(
            V2Projection.dataset_id == id,
            V2Projection.state.in_(("building", "ready", "promoted")),
        )
        .order_by(V2Projection.generation)
    ]


@app.post("/v2/dataset/{id}/projection/{projection_id}/promote")
def promote_v2_projection(
    id: int,
    projection_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Explicit layout switch (D26: promotion is owner-explicit by
    default; auto_promote is a per-dataset opt-in). Applies the retention
    policy (D25) to superseded generations."""
    dataset = DatasetTable().get_record_by_id(session, id)
    require_dataset_owner(dataset, current_user)

    import serving_v2

    if not serving_v2.is_v2_dataset(dataset):
        raise HTTPException(
            status_code=400, detail="Promotion requires a v2-engine dataset"
        )
    from shared.analysis import promote_projection

    try:
        result = promote_projection(session, id, projection_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "ok", **result}


# A string Python's float() would accept as a finite number (whitespace
# allowed either side; inf/nan deliberately excluded — the Python path drops
# those as non-finite). Used by the PostgreSQL metadata aggregation below.
_NUMERIC_TEXT_RE = r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$"
# Tokens the categorical branch skips (after trim + lower), mirroring
# get_metadata_fields_for_dataset plus the non-finite spellings float()
# accepts and the Python path then discards.
_NULLISH_TOKENS = "('nan', 'none', 'null', 'inf', '-inf', 'infinity', '-infinity')"


def get_metadata_fields_json(
    session: Session, dataset_id: int, mode: str = "full", field: Optional[str] = None
):
    """``get_metadata_fields_for_dataset`` serialised by PostgreSQL, or
    ``None`` (any other dialect, or no metadata table) so the caller falls
    back to the Python version. ``mode`` is 'full' | 'summary' | 'field'
    (see app_server/metadata_summary.py for the views; 'field' serves only
    the column called ``field``, with its values).

    The Python version runs one SELECT per column, materialises every
    value as a Python object, classifies it, builds one dict per value and
    then lets FastAPI's generic encoder walk the whole thing — for a 100k
    row dataset with a dozen columns that is seconds of GIL-bound CPU per
    page load, concurrent with the point stream and with every other
    viewer. Here each column is two short statements: a count of
    float()-shaped values (ANY numeric value makes the field numeric,
    exactly like the Python path), then one json_agg of either the numeric
    values (cast to float8) or the trimmed categorical values plus their
    distinct list in C-collation (codepoint) order — the same order
    Python's sorted() gives. Python only concatenates the column
    documents."""
    from sqlalchemy import Boolean, MetaData, Table
    from sqlalchemy.exc import NoSuchTableError

    if session.get_bind().dialect.name != "postgresql":
        return None
    table_name = f"metadata-table-{dataset_id}"
    try:
        metadata_table = Table(table_name, MetaData(), autoload_with=session.bind)
    except NoSuchTableError:
        return "[]"
    except Exception as e:
        print(f"Error getting metadata fields: {e}")
        return "[]"

    qtable = '"' + table_name.replace('"', '""') + '"'
    parts = []
    from metadata_summary import MAX_UNIQUE_VALUES, SAMPLE_SIZE

    summary = mode == "summary"
    for column in metadata_table.columns:
        if column.name in ("object_id", "dataset_id", "sisters"):
            continue
        if mode == "field" and column.name != field:
            continue
        qcol = '"' + column.name.replace('"', '""') + '"'
        # Booleans stringify as 'true'/'false' in SQL but float(True) is
        # 1.0 in Python: cast them to int text first so both agree.
        if isinstance(column.type, Boolean):
            value_text = f"({qcol}::int)::text"
        else:
            value_text = f"{qcol}::text"
        base = (
            f"SELECT object_id, {value_text} AS t FROM {qtable} "
            f"WHERE {qcol} IS NOT NULL"
        )
        info = {"name": column.name, "type": str(column.type)}
        try:
            n_numeric = session.execute(
                text(f"SELECT count(*) FROM ({base}) v WHERE t ~ :re"),
                {"re": _NUMERIC_TEXT_RE},
            ).scalar() or 0
            if n_numeric:
                info.update(is_numeric=True, is_categorical=False)
                if summary:
                    nums = (
                        f"SELECT btrim(t, E' \\t\\n\\r')::float8 AS v "
                        f"FROM ({base}) v0 WHERE t ~ :re"
                    )
                    row = session.execute(
                        text(
                            "SELECT count(*), min(v), max(v), bool_and(v = trunc(v)), "
                            "coalesce((SELECT json_agg(s.v) FROM (SELECT v FROM "
                            f"({nums}) n2 LIMIT {int(SAMPLE_SIZE)}) s), '[]')::text "
                            f"FROM ({nums}) n1"
                        ),
                        {"re": _NUMERIC_TEXT_RE},
                    ).one()
                    extra = {
                        "count": int(row[0]), "min": float(row[1]), "max": float(row[2]),
                        "all_integers": bool(row[3]),
                    }
                    parts.append(
                        json.dumps({**info, "values": [], **extra}, separators=(",", ":"))[:-1]
                        + f',"sample":{row[4]}}}'
                    )
                    continue
                values_json = session.execute(
                    text(
                        "SELECT coalesce(json_agg(json_build_object("
                        "'object_id', object_id, 'value', "
                        "btrim(t, E' \\t\\n\\r')::float8)), '[]')::text "
                        f"FROM ({base}) v WHERE t ~ :re"
                    ),
                    {"re": _NUMERIC_TEXT_RE},
                ).scalar()
                parts.append(
                    json.dumps(info, separators=(",", ":"))[:-1]
                    + f',"values":{values_json}}}'
                )
                continue
            cat = (
                f"SELECT object_id, btrim(t, E' \\t\\n\\r') AS u FROM ({base}) v "
                f"WHERE NOT (t ~ :re) AND btrim(t, E' \\t\\n\\r') <> '' "
                f"AND lower(btrim(t, E' \\t\\n\\r')) NOT IN {_NULLISH_TOKENS}"
            )
            values_expr = (
                "'[]'::text" if summary else
                "coalesce(json_agg(json_build_object('object_id', object_id, 'value', u)), '[]')::text"
            )
            sample_expr = (
                "coalesce((SELECT json_agg(s.u) FROM (SELECT u FROM "
                f"({cat}) c3 LIMIT {int(SAMPLE_SIZE)}) s), '[]')::text"
                if summary else "NULL"
            )
            # unique_values is capped at MAX_UNIQUE_VALUES (the first N in
            # "C" order — deterministic, and the DISTINCT + LIMIT keeps a
            # 100k-distinct text column from being aggregated whole);
            # unique_count is the true distinct count.
            row = session.execute(
                text(
                    f"SELECT count(*), {values_expr}, "
                    "coalesce((SELECT json_agg(d.u ORDER BY d.u COLLATE \"C\") "
                    f"FROM (SELECT u FROM ({cat}) c2 GROUP BY u "
                    f"ORDER BY u COLLATE \"C\" LIMIT {int(MAX_UNIQUE_VALUES)}) d), '[]')::text, "
                    f"{sample_expr}, "
                    f"(SELECT count(DISTINCT u) FROM ({cat}) c4) "
                    f"FROM ({cat}) c1"
                ),
                {"re": _NUMERIC_TEXT_RE},
            ).one()
            if row[0]:
                info.update(is_numeric=False, is_categorical=True)
                unique_count = int(row[4] or 0)
                info["unique_count"] = unique_count
                if unique_count > MAX_UNIQUE_VALUES:
                    info["unique_values_truncated"] = True
                if summary:
                    info["count"] = int(row[0])
                    parts.append(
                        json.dumps(info, separators=(",", ":"))[:-1]
                        + f',"values":[],"unique_values":{row[2]},"sample":{row[3]}}}'
                    )
                else:
                    parts.append(
                        json.dumps(info, separators=(",", ":"))[:-1]
                        + f',"values":{row[1]},"unique_values":{row[2]}}}'
                    )
            else:
                info.update(is_numeric=False, is_categorical=False)
                if summary:
                    info["count"] = 0
                parts.append(
                    json.dumps(info, separators=(",", ":"))[:-1] + ',"values":[]}'
                )
        except Exception as e:
            # Same shape as the Python path's per-column failure.
            session.rollback()
            logger.warning(f"metadata column {column.name} of dataset {dataset_id}: {e}")
            info.update(is_numeric=False, is_categorical=False)
            if summary:
                info["count"] = 0
            parts.append(json.dumps(info, separators=(",", ":"))[:-1] + ',"values":[]}')
    return "[" + ",".join(parts) + "]"


def _metadata_view(fields, mode: str, field: Optional[str]):
    """Apply the summary / single-field view to a full Python document."""
    from metadata_summary import pick_field, summarize_fields

    if mode == "field":
        return pick_field(fields, field or "")
    if mode == "summary":
        return summarize_fields(fields)
    return fields


# Helper function to get metadata fields and statistics for a dataset
def get_metadata_fields_for_dataset(session: Session, dataset_id: int):
    """Get metadata field names and their statistics (min/max for numeric fields, unique values for categorical)."""
    from sqlalchemy import Table, MetaData, func, inspect
    from sqlalchemy.exc import NoSuchTableError

    table_name = f"metadata-table-{dataset_id}"
    metadata_fields = []

    try:
        # Try to reflect the metadata table
        meta = MetaData()
        metadata_table = Table(table_name, meta, autoload_with=session.bind)

        # Get column info
        for column in metadata_table.columns:
            # Skip object_id, dataset_id, and sisters columns
            if column.name in ['object_id', 'dataset_id', 'sisters']:
                continue

            field_info = {
                'name': column.name,
                'type': str(column.type),
                'values': []
            }

            # Try to get statistics for numeric-like columns
            try:
                # Get all non-null values for this column
                result = session.execute(
                    metadata_table.select().with_only_columns(
                        metadata_table.c.object_id,
                        column
                    ).where(column.isnot(None))
                ).fetchall()

                # Extract values and try to convert to numbers
                numeric_values_with_ids = []
                categorical_values_with_ids = []
                unique_categories = set()

                for row in result:
                    obj_id = row[0]
                    val = row[1]
                    if val is not None:
                        try:
                            # Try to convert to float
                            import math
                            num_val = float(val)
                            # Skip NaN and Infinity values as they are not JSON compliant
                            if math.isfinite(num_val):
                                numeric_values_with_ids.append({'object_id': obj_id, 'value': num_val})
                        except (ValueError, TypeError):
                            # It's a categorical/text value
                            str_val = str(val).strip()
                            if str_val and str_val.lower() not in ('nan', 'none', 'null'):
                                categorical_values_with_ids.append({'object_id': obj_id, 'value': str_val})
                                unique_categories.add(str_val)

                if len(numeric_values_with_ids) > 0:
                    field_info['values'] = numeric_values_with_ids
                    field_info['is_numeric'] = True
                    field_info['is_categorical'] = False
                elif len(categorical_values_with_ids) > 0:
                    field_info['values'] = categorical_values_with_ids
                    field_info['is_numeric'] = False
                    field_info['is_categorical'] = True
                    field_info['unique_values'] = sorted(list(unique_categories))
                    from metadata_summary import cap_unique_values
                    cap_unique_values(field_info)
                else:
                    field_info['is_numeric'] = False
                    field_info['is_categorical'] = False

            except Exception as e:
                field_info['is_numeric'] = False
                field_info['is_categorical'] = False

            metadata_fields.append(field_info)

    except NoSuchTableError:
        # No metadata table exists for this dataset
        pass
    except Exception as e:
        print(f"Error getting metadata fields: {e}")

    return metadata_fields


# FastAPI endpoint retrieves metadata for a specific dataset by its ID
@app.get("/dataset/{id}/metadata")
def get_dataset_metadata(
    id: int,
    fields: Optional[str] = Query(None, description="'summary': every field without values, plus count/min/max/all_integers/unique_values and a value sample (what the map needs to list and pre-classify fields)."),
    field: Optional[str] = Query(None, description="Return only this field, with its values."),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_id(session, id)

    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    # Check if the dataset is public or the user has access
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )

    import serving_v2
    from metadata_summary import metadata_view_mode

    mode = metadata_view_mode(fields, field)
    if serving_v2.is_v2_dataset(dataset):
        return _metadata_view(serving_v2.get_metadata_fields(session, dataset), mode, field)
    fields_json = get_metadata_fields_json(session, id, mode=mode, field=field)
    if fields_json is not None:
        return Response(content=fields_json, media_type="application/json")
    return _metadata_view(get_metadata_fields_for_dataset(session, id), mode, field)


# FastAPI endpoint retrieves metadata for a specific dataset by its slug
@app.get("/dataset/slug/{slug}/metadata")
def get_dataset_metadata_by_slug(
    slug: str,
    fields: Optional[str] = Query(None, description="'summary': every field without values, plus count/min/max/all_integers/unique_values and a value sample (what the map needs to list and pre-classify fields)."),
    field: Optional[str] = Query(None, description="Return only this field, with its values."),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    require_dataset_read_access(dataset, current_user)

    import serving_v2
    from metadata_summary import metadata_view_mode

    mode = metadata_view_mode(fields, field)
    if serving_v2.is_v2_dataset(dataset):
        return _metadata_view(serving_v2.get_metadata_fields(session, dataset), mode, field)

    fields_json = get_metadata_fields_json(session, dataset.id, mode=mode, field=field)
    if fields_json is not None:
        return Response(content=fields_json, media_type="application/json")
    return _metadata_view(get_metadata_fields_for_dataset(session, dataset.id), mode, field)

@app.post("/dataset/{dataset_slug}/generate-thumbnails")
def manually_generate_thumbnails(
    dataset_slug: str,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Manually trigger thumbnail generation for a dataset."""
    try:
        # Verify dataset exists and user has access
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # Check access permissions - only allow owner or admin
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(status_code=403, detail="Only dataset owner can trigger thumbnail generation")

        # Get dataset data in the same format as processing pipeline
        from processing_server.utils.data import get_data_from_folder, get_data_from_csv

        try:
            # Load raw data based on dataset type
            if dataset.data_type == "csv":
                raw_data = get_data_from_csv(dataset)
            elif dataset.data_type in ["folder", "live_folder"]:
                raw_data = get_data_from_folder(dataset, None)
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported dataset type: {dataset.data_type}")

            logger.info(f"Loaded {len(raw_data)} items for thumbnail generation")

        except Exception as e:
            logger.error(f"Error loading dataset data: {e}")
            raise HTTPException(status_code=500, detail="Error loading dataset data")

        # Import thumbnail generation function
        from processing_server.utils.thumbnail import generate_thumbnails_for_dataset

        # Trigger thumbnail generation
        try:
            atlas_keys, metadata_key = generate_thumbnails_for_dataset(
                raw_data=raw_data,
                dataset_slug=dataset_slug,
                dataset_id=dataset.id,
                new_files_with_identifiers=None
            )

            return {
                "success": True,
                "message": f"Thumbnail generation completed for dataset {dataset_slug}",
                "atlas_count": len(atlas_keys) if atlas_keys else 0,
                "has_metadata": metadata_key is not None,
                "atlas_keys": atlas_keys,
                "metadata_key": metadata_key
            }

        except Exception as e:
            logger.error(f"Error during thumbnail generation: {e}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=500, detail="Thumbnail generation failed")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in manual thumbnail generation for {dataset_slug}: {e}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="Internal server error")


class summarizeBody(BaseModel):
    ids: list


class itemCardsBody(BaseModel):
    ids: List[int]


# What the map needs to draw a card for each of the items in view (the
# cards a mail landscape draws on demand, ADR-082 addendum). v2 datasets
# only; a legacy dataset has no cards and answers an empty list.
@app.post("/dataset/{id}/item-cards")
def get_item_cards(
    id: int,
    body: itemCardsBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    require_dataset_read_access(dataset, current_user)

    import serving_v2

    if not serving_v2.is_v2_dataset(dataset):
        return []
    if len(body.ids) > serving_v2.ITEM_CARD_MAX_IDS:
        raise HTTPException(
            status_code=422,
            detail=f"At most {serving_v2.ITEM_CARD_MAX_IDS} ids per request",
        )
    return serving_v2.item_cards(session, dataset.id, body.ids)


# FastAPI endpoint summarizes a set of texts (from objects in a dataset) using the OpenAI API
@app.post("/dataset/{id}/summarize")
def summarize_data(
    id: int,
    body: summarizeBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    try:
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_id(session, id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        require_dataset_read_access(dataset, current_user)
        description = dataset.description

        import serving_v2

        # Concatenation of the texts in set of objects (limited to the first 1000 characters of each object text)
        if serving_v2.is_v2_dataset(dataset):
            texts = [text for _, text in serving_v2.get_item_texts(session, body.ids, max_chars=1000)]
        else:
            object_table = ObjectTable()
            texts = [object[1][:1000] for object in object_table.get_text_by_ids(session, body.ids)]
        if not texts:
            raise HTTPException(status_code=404, detail="None of the requested items has text to summarize")

        messages = [
            {
                "role": "user",
                "content": f"Below are 10 {description}s. Your task is to synthesize the information and provide one, clear, high-level sentence that captures the overarching themes, problem statements, technologies, and communities involved. Avoid referencing or enumerating individual abstracts, and do not use quotes. It is very important that this is AT MOST one sentence, and should not exceed 30 words",
            },
            {
                "role": "user",
                "content": "\n".join(texts),
            },
        ]

        summary = get_chat_completion_response(
            model=get_chat_model(),
            messages=messages,
            max_tokens=100,
            temperature=0.5,
        )
        return summary
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[summarize] Error for dataset {id}: {e}")
        import traceback
        logger.error(f"[summarize] Traceback: {traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="Summarization failed")

def get_word_embeddings(word):
    embeddings = get_embedding_response(
        input=word, model=get_embedding_model(),
        task_type="RETRIEVAL_QUERY",
    )
    return embeddings


def dot_product(word_embeddings, target_embeddings):
    assert len(word_embeddings) == len(target_embeddings)
    result = 0
    for i in range(len(word_embeddings)):
        result += float(word_embeddings[i]) * float(target_embeddings[i])
    return result


# Computes the cosine similarity of the dataset object embeddings with the embeddings of 2 axes words defined by user, and maps the result to the x-axis and y-axis for visualization purposes
@app.post("/manipulate/{dataset_id}")
def get_embeddings(
    dataset_id: int,
    word_for_x_axis: str = "",
    word_for_y_axis: str = "",
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_row = DatasetTable().get_record_by_id(session, dataset_id)
    require_dataset_read_access(dataset_row, current_user)

    import serving_v2

    if serving_v2.is_v2_dataset(dataset_row):
        if not word_for_x_axis and not word_for_y_axis:
            raise HTTPException(status_code=400, detail="Both words cannot be empty")
        try:
            return serving_v2.semantic_axes(session, dataset_row, word_for_x_axis, word_for_y_axis)
        except serving_v2.V2SearchNotReady as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    # Get the table having all the objects
    object_table = ObjectTable()
    dataset = object_table.get_record_by_id(session, dataset_id)
    # filter out all the objects with the correct dataset_it
    dataset = object_table.get_objects_by_dataset(session, dataset)

    # get the word embeddings associated with the two words, the word for the x_axis ans the word representing the y_axis
    x_embedding = np.array(get_word_embeddings(word_for_x_axis)).reshape(1, -1)
    y_embedding = np.array(get_word_embeddings(word_for_y_axis)).reshape(1, -1)
    # Update the dataset to incluse x ans y such that:
    #   x is the cosine similarity of each record and x_embedding
    #   y is the cosine similarity of each record and y_embedding
    reduced_objects = []
    if word_for_x_axis == "" and word_for_y_axis == "":

        class CustomError(Exception):
            def __init__(self, message):
                self.message = message
                super().__init__(self.message)

        raise CustomError("Both words cannot be empty")
    elif word_for_x_axis == "":
        logger.info("the word for x axis was empty, so we are in here")
        for object in dataset:
            embedding = np.array(object.embedding).reshape(1, -1)
            y = -cosine_similarity(embedding, y_embedding)[0][0]
            x = -y
            reduced_objects.append(
                {
                    "object_id": object.id,
                    "x": x,
                    "y": y,
                    "title": object.title,
                    "group": object.group,
                    "date": object.date,
                }
            )
        # Return the dataset in a format that is expected for display.
        return reduced_objects
    elif word_for_y_axis == "":
        for object in dataset:
            embedding = np.array(object.embedding).reshape(1, -1)
            x = cosine_similarity(embedding, x_embedding)[0][0] * 100
            y = -x
            reduced_objects.append(
                {
                    "object_id": object.id,
                    "x": x,
                    "y": y,
                    "title": object.title,
                    "group": object.group,
                    "date": object.date,
                }
            )
        # Return the dataset in a format that is expected for display.
        logger.debug([obj["x"] for obj in reduced_objects])
        return reduced_objects
    else:
        for object in dataset:
            embedding = np.array(object.embedding).reshape(1, -1)
            x = cosine_similarity(embedding, x_embedding)[0][0]
            y = -cosine_similarity(embedding, y_embedding)[0][0]
            reduced_objects.append(
                {
                    "object_id": object.id,
                    "x": x,
                    "y": y,
                    "title": object.title,
                    "group": object.group,
                    "date": object.date,
                }
            )
        # Return the dataset in a format that is expected for display.
        return reduced_objects


# Retrieve a serialized reducer object from a file and deserialize it using Python's pickle module
def get_reducer(reducer_id: int):
    reducer_string = get_file(f"reducers/reducer_{reducer_id}.pkl")

    if reducer_string is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reducer file not found for reducer_id {reducer_id}. The dataset may not be processed yet."
        )

    logger.debug(f"reducer_string: {reducer_string[:100]}")  # Print part of the content

    try:
        reducer = pickle.loads(reducer_string)
    except Exception as e:
        # Print the stack trace to understand where the error is happening
        logger.error(f"Error during unpickling: {e}")
        logger.error("Traceback:")
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail="Failed to load reducer"
        )
    return reducer


def _project_embedding_via_knn(
    session: Session,
    dataset_id: int,
    reducer_id: int,
    query_embedding: list,
    k: int = 10,
) -> list:
    """Fallback projection used when the pickled UMAP reducer can't be loaded
    (typically due to a numba/UMAP version skew between the run that produced
    the pickle and the currently-installed packages). Finds the query's
    nearest neighbours in high-dim embedding space and returns a softmax-
    weighted average of their stored 2D coordinates from `reduced_object`.
    """
    rows = (
        session.query(ReducedObject.x, ReducedObject.y, Object.embedding)
        .join(Object, Object.id == ReducedObject.object_id)
        .filter(ReducedObject.dataset_id == dataset_id)
        .filter(ReducedObject.reducer_id == reducer_id)
        .all()
    )
    rows = [r for r in rows if r.embedding]
    if not rows:
        raise HTTPException(
            status_code=404,
            detail="No reduced objects available to project the query against."
        )

    xs = np.array([r.x for r in rows], dtype=np.float64)
    ys = np.array([r.y for r in rows], dtype=np.float64)
    embeddings = np.asarray([r.embedding for r in rows], dtype=np.float64)
    query = np.asarray(query_embedding, dtype=np.float64).reshape(1, -1)

    sims = cosine_similarity(query, embeddings)[0]

    k = min(k, len(sims))
    top_idx = np.argpartition(-sims, k - 1)[:k]
    top_sims = sims[top_idx]
    weights = np.exp(top_sims - top_sims.max())
    weights = weights / weights.sum()

    x = float(np.sum(weights * xs[top_idx]))
    y = float(np.sum(weights * ys[top_idx]))
    return [x, y]


@app.get(
    "/dataset/{id}/search",
    tags=["search"],
    summary="Semantic search in a dataset",
    description=(
        "Returns the top-k nearest neighbours to the query. The "
        "embedding model used is whatever the dataset was created "
        "with (recorded in `dataset.settings.embedding_model`)."
    ),
)
def get_search_result(
    id: int,
    query: str = "",
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    try:
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_id(session, id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        require_dataset_read_access(dataset, current_user)

        # v2 datasets have no legacy reducer: the query is embedded with the
        # dataset's frozen space and placed with the promoted projection's
        # model (k-NN fallback), the same [x, y] contract the client draws
        # its search marker from.
        import serving_v2

        if serving_v2.is_v2_dataset(dataset):
            try:
                return serving_v2.project_query(session, dataset.id, query)
            except serving_v2.V2SearchNotReady as exc:
                raise HTTPException(status_code=404, detail=str(exc))

        primary_reducer = dataset_table.get_primary_reducer(session, dataset)
        if primary_reducer is None:
            raise HTTPException(
                status_code=404,
                detail="No primary reducer found for this dataset."
            )

        embeddings = get_embedding_response(
            input=query, model=get_embedding_model(),
            task_type="RETRIEVAL_QUERY",
        )

        try:
            reducer = get_reducer(primary_reducer.id)
            coords = reducer.transform([embeddings])
            return coords.tolist()[0]
        except HTTPException as he:
            # 404 means the reducer file is missing — surface that. Other
            # errors here are unpickle failures (e.g. numba/UMAP version
            # skew like `Dispatcher._rebuild() got an unexpected keyword
            # argument 'impl_kind'`); fall back to a k-NN projection so
            # search still works without reprocessing the dataset.
            if he.status_code == 404:
                raise
            logger.warning(
                f"[search] Reducer {primary_reducer.id} unpickle failed "
                f"({he.detail}); falling back to k-NN projection."
            )
            return _project_embedding_via_knn(
                session, dataset.id, primary_reducer.id, embeddings
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[search] Error for dataset {id}, query='{query}': {e}")
        raise HTTPException(status_code=500, detail="Search failed")


@app.get("/dataset/{id}/keyword-search")
def get_keyword_search_result(
    id: int,
    query: str = "",
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    try:
        cleaned = query.strip()
        if not cleaned:
            return {"matching_ids": []}

        dataset = DatasetTable().get_record_by_id(session, id)
        require_dataset_read_access(dataset, current_user)

        import serving_v2

        if serving_v2.is_v2_dataset(dataset):
            return {
                "matching_ids": serving_v2.get_keyword_match_ids(
                    session, dataset, cleaned
                )
            }

        object_table = ObjectTable()
        matching_ids = object_table.get_ids_by_keyword(session, id, cleaned)
        return {"matching_ids": matching_ids}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[keyword-search] Error for dataset {id}, query='{query}': {e}")
        raise HTTPException(status_code=500, detail="Keyword search failed")


class GenerateBody(BaseModel):
    prompt: str


def get_primary_reducer_id_for_dataset(dataset_id: int, session: Session) -> int:

    # Build a SQL query using select
    stmt = select(reducer_association_table.c.reducer_id).where(
        reducer_association_table.c.dataset_id == dataset_id
    )

    # Execute the query to get reducer_id
    result = session.execute(stmt).fetchone()

    if not result:
        raise HTTPException(
            status_code=404, detail="No reducers associated with this dataset"
        )

    reducer_id = result[
        0
    ]  # Get the first (and only) column in the result row which should be reducer_id
    return reducer_id


# Generate a research project idea with title, description, image based on a user prompt
@app.post("/dataset/{id}/generate")
def generate_data(
    id: int,
    body: GenerateBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    # The idea is placed on this dataset's map, so the caller must be able
    # to see it (anonymous viewers of a public map included).
    require_dataset_read_access(DatasetTable().get_record_by_id(session, id), current_user)
    prompt = (
        body.prompt + '\nRespond in JSON format, e.g. {"title": "", "description": ""}'
    )
    messages = [
        {
            "role": "user",
            "content": prompt,
        },
    ]

    try:
        idea_response = get_chat_completion_response(
            model=get_chat_model(),
            messages=messages,
            max_tokens=2000,
            temperature=0.5,
        )

        # Log the response for debugging
        logger.info(f"Raw idea response from Chat Model: '{idea_response}'")

        if not idea_response or idea_response.strip() == "":
            logger.warning("Warning: Empty response from Chat Model in generate_data")
            raise HTTPException(
                status_code=500,
                detail="Empty response from AI service. Please try again."
            )

        # Try to parse JSON with error handling
        try:
            # First attempt direct JSON parsing
            idea_text_json = json.loads(idea_response)
        except json.JSONDecodeError:
            # Find JSON-like patterns in the content
            logger.debug("Attempting to extract JSON from response text")
            json_pattern = r'({.*})'
            match = re.search(json_pattern, idea_response, re.DOTALL)
            if match:
                json_str = match.group(1)
                logger.debug(f"Extracted JSON: {json_str}")
                idea_text_json = json.loads(json_str)
            else:
                logger.warning("No JSON pattern found in response")
                logger.warning(f"Full response content: {idea_response}")
                raise HTTPException(
                    status_code=500,
                    detail="AI service returned invalid JSON format. Please try again."
                )

        # Validate required fields
        if "description" not in idea_text_json:
            logger.warning("Warning: Missing 'description' field in JSON response")
            raise HTTPException(
                status_code=500,
                detail="AI service response missing required fields. Please try again."
            )

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        logger.error(f"Error in generate_data call: {str(e)}")
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail="Failed to generate idea"
        )

    import serving_v2

    dataset = DatasetTable().get_record_by_id(session, id)
    v2_dataset = dataset is not None and serving_v2.is_v2_dataset(dataset)
    if v2_dataset:
        # v2: the idea is embedded in the dataset's FROZEN space and placed
        # with the promoted projection model — the same leg the search bar
        # and the comparative overlays use.
        projection = serving_v2._promoted_projection(session, id)
        if projection is None:
            raise HTTPException(
                status_code=409,
                detail="This dataset has no promoted layout yet; wait for processing to finish.",
            )
        try:
            _space, vectors = serving_v2._embed_words(session, id, [idea_text_json["description"]])
            xy_embeddings = serving_v2._project_vectors(projection, vectors)
        except serving_v2.V2SearchNotReady as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except serving_v2.OverlaySkipped as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    else:
        embedding_response = get_embedding_response(
            input=idea_text_json["description"],
            model=get_embedding_model(),
            task_type="RETRIEVAL_QUERY",
        )

    messages = [
        {
            "role": "user",
            "content": "I have a new research project idea. I need a hero image for this idea. I would like to prompt an AI image generation model to make this image for me. Can you provide a prompt for this image generation model to make this image? \n\nDescription: "
            + idea_text_json["description"][0:900],
        },
    ]

    prompt_response = get_chat_completion_response(
        model=get_chat_model(),
        messages=messages,
        max_tokens=2000,
        temperature=0.5,
    )

    # Truncate the prompt to fit within DALL-E's 1000 character limit
    image_prompt = prompt_response[:1000] if len(prompt_response) > 1000 else prompt_response
    logger.debug(f"Image prompt length: {len(image_prompt)} characters")

    # Check if image generation is available, otherwise use fallback
    if is_image_generation_available():
        # Use the image client for image generation
        try:
            image_response = get_image_response(
                prompt=image_prompt, n=1, size="1024x1024"
            )
        except Exception as e:
            logger.warning(f"Image generation failed, using fallback: {e}")
            image_response = "https://placehold.co/1024x1024"
    else:
        # Use fallback placeholder image when no image model is configured
        logger.info("No image generation provider configured, using fallback placeholder")
        image_response = "https://placehold.co/1024x1024"

    if not v2_dataset:
        reducer_id = get_primary_reducer_id_for_dataset(id, session)

        logger.debug(f"reducer_id: {reducer_id}")

        reducer = get_reducer(reducer_id)
        xy_embeddings = reducer.transform([embedding_response]).tolist()
    idea_text_json["x"] = float(xy_embeddings[0][0])
    idea_text_json["y"] = float(xy_embeddings[0][1])
    idea_text_json["heroImageUrl"] = image_response

    return idea_text_json

@app.get("/upload/sheet/preview")
def get_sheet_preview(
    url: str = "",
    sheet_name: str = "",
    current_user = Depends(get_current_user),
):
    require_signed_in(current_user)
    logger.info("Getting sheet data for preview")
    try:
        sheet_data, column_names  = get_data_from_google_sheets(url, sheet_name)
        return {"raw_csv": sheet_data, "name": sheet_name}
    except ValueError as err:
        # Handle credentials validation errors
        logger.error(f"Google Sheets credentials error: {err}")
        raise HTTPException(
            status_code=400,
            detail=f"Google Sheets access unavailable: {str(err)}"
        )
    except Exception as err:
        logger.error(f"unexpected {err=}, {type(err)=}")
        raise HTTPException(status_code=404, detail="Sheet not found")

class CSVUploadBody(BaseModel):
    name: str
    slug: str
    description: str
    public: bool
    topics: list
    csv_string: str
    field_map: dict
    # Per-call pipeline overrides (ADR-056 Phase A). Optional; omitted
    # fields fall through to the system_settings snapshot at dataset
    # creation. Validated against the canonical Pydantic model in
    # shared/ai_client/settings_schema.py so a typo fails loud (422).
    settings: Optional["PipelineSettings"] = None
    # v2 engine only (ADR-069): which source columns become content parts
    # (per-field embeddings). Omitted → auto-detected (mapped title/text +
    # long-text columns). key_column pins row identity for re-upload diffs.
    content_columns: Optional[List[str]] = None
    key_column: Optional[str] = None


def _decide_embedding_pair_or_422(
    settings_seed: Optional[dict], *, v2: bool, origin: str = "your AI Settings"
) -> None:
    """Every door decides the embedding provider/model pair BEFORE the
    dataset row exists, through the resolver both engines share
    (``shared.ai_client.settings.resolve_embedding_space``) — Generate,
    CSV, folder, live URL and push all take the same decision for the
    same settings.

    v2 doors stamp the pair into the seed (the dataset records what its
    space is frozen with). Legacy doors validate the DEPLOYMENT pair —
    the legacy engine embeds with it regardless of the seed — and record
    THAT pair on the seed too, so ``dataset.settings`` never claims a
    provider/model the vectors did not come from (``make migrate-v2``
    declares the v2 space from this record). A user tier that pins a
    different pair is logged, not honoured, on this engine. An
    incompatible pair — a user's AI Settings pinning one provider while
    the model belongs to another, or a deployment whose EMBEDDING_MODEL
    names another provider's model — is a 422 the person can act on, not
    a build that fails one embed request at a time."""
    from shared.ai_client.settings import EmbeddingConfigError, resolve_embedding_space
    from shared.ingest.spaces import stamp_embedding_pair

    try:
        if v2:
            stamp_embedding_pair(settings_seed if settings_seed is not None else {}, origin=origin)
        else:
            provider, model = resolve_embedding_space({}, origin="the deployment settings")
            if settings_seed is not None:
                pinned = (
                    settings_seed.get("embedding_provider") or None,
                    settings_seed.get("embedding_model") or None,
                )
                if any(pinned) and pinned != (provider, model):
                    logger.warning(
                        f"upload settings pin embedding pair {pinned[0]}/{pinned[1]} "
                        f"but this dataset runs on the legacy engine, which embeds "
                        f"with the deployment's {provider}/{model}; recording the "
                        "deployment pair on the dataset"
                    )
                settings_seed["embedding_provider"] = provider
                settings_seed["embedding_model"] = model
    except EmbeddingConfigError as exc:
        raise HTTPException(
            status_code=422, detail=f"Cannot create the dataset: {exc}"
        )


def _decide_engine_or_422(
    door: str,
    request_overrides: Optional[dict],
    settings_seed: Optional[dict],
    *,
    label: str,
    source_type: Optional[str] = None,
) -> EngineDecision:
    """Decide which engine this door creates its dataset on (ADR-078):
    request ``settings.engine`` > user / tenant AI Settings pin >
    deployment default (``default_engine`` in AI Settings →
    ``LATENTLAB_DEFAULT_ENGINE`` → legacy), gated by the door's parity
    level in ``shared.engine_routing.DOOR_V2_SUPPORT``. An explicit ask
    the door cannot honour is a 422 with the reason, never a dataset row
    no engine will advance. One log line per decision."""
    try:
        decision = decide_engine(
            door,
            request_overrides=request_overrides,
            settings_seed=settings_seed,
            source_type=source_type,
        )
    except EngineUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    logger.info(f"{label}: {describe_decision(decision)}")
    return decision


def _upload_sheet_v2(
    body: "CSVUploadBody",
    sheet_data,
    field_map,
    current_user,
    session,
    request_overrides,
    notes,
):
    """Backend-redesign front door (ADR-069): create the dataset on the v2
    ingest engine — content-hash diffed items, per-field chunks/embeddings,
    job-queue DAG. Requires job workers (LATENTLAB_JOB_WORKERS > 0) on the
    processing server to drain; the finalize job flips status to complete."""
    from shared.database.v2.models import Source as V2Source
    from shared.ingest import build_deliveries, ensure_primary_space, upsert_batch
    from shared.jobs import enqueue

    settings_seed = build_dataset_settings_seed(current_user, request_overrides) or {}
    settings_seed["engine"] = "v2"
    _decide_embedding_pair_or_422(settings_seed, v2=True)

    dataset = DatasetTable().create_record(
        session,
        name=body.name,
        slug=body.slug,
        description=body.description,
        owner_id=str(current_user.id),
        owner_email=current_user.email,
        public=effective_public(body.public, current_user),
        data_type="csv",
        notes=notes,
        settings=settings_seed,
        status="processing",
    )
    session.commit()

    try:
        space = ensure_primary_space(session, dataset.id, settings_seed)
        source = V2Source(
            dataset_id=dataset.id,
            adapter_type="upload",
            config={
                "field_map": field_map,
                "content_columns": body.content_columns,
                "key_column": body.key_column,
            },
        )
        session.add(source)
        session.commit()

        deliveries = build_deliveries(
            sheet_data,
            field_map,
            content_columns=body.content_columns,
            key_column=body.key_column,
        )
        result = upsert_batch(session, source, deliveries, space.id, snapshot=True)

        # Raw-batch retention (Phase 4): keep the translated deliveries so
        # /reprocess can re-run the REAL ingest (and heal lost derived
        # rows), not just refit the layout. Best-effort — persist_raw_batch
        # logs and returns None on storage failure.
        from shared.ingest import persist_raw_batch

        persist_raw_batch(session, source, deliveries)

        # Follow-ups (projection fit, topics per topic_mode, finalize) via
        # the shared reconciliation-based scheduler — the same semantics
        # the live sync and re-ingest paths use.
        from shared.ingest.engine import schedule_batch_followups

        schedule_batch_followups(
            session,
            dataset.id,
            space.id,
            result,
            batch_label="initial",
            dataset_status="processing",
            dataset_settings=settings_seed,
        )
    except Exception:
        # The dataset row committed above — a failure here must not leave a
        # ghost stuck on 'processing' that nothing will ever advance.
        session.rollback()
        try:
            dataset.status = "error"
            session.commit()
        except Exception:
            logger.exception(
                f"upload_sheet[{body.slug}]: could not mark dataset "
                f"{dataset.id} as error after failed v2 setup"
            )
        raise

    logger.info(
        f"upload_sheet[{body.slug}]: v2 engine — {len(result.created)} items, "
        f"{len(result.jobs)} jobs enqueued (workers must be running: "
        f"LATENTLAB_JOB_WORKERS > 0)"
    )
    return {"status": "success", "slug": dataset.slug, "dataset_id": dataset.id, "engine": "v2"}


# Upload data from a Google Sheets document into a database
@app.post(
    "/upload/sheet",
    dependencies=[Depends(require_upload_method(UPLOAD_SHEET))],
    tags=["uploads"],
    summary="Upload a CSV / Google Sheet to create a dataset",
    description=(
        "Multipart form upload. Becomes one Object per row; the "
        "pipeline infers field types, generates embeddings, runs "
        "topic extraction + clustering. Poll GET /dataset/{id} until "
        "status == 'complete' before searching."
    ),
)
def upload_sheet(
    body: CSVUploadBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
    notes = None,
):

    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required to upload datasets")

    # The slug names the storage prefix and the URL: shape-check it and
    # refuse one that is taken BEFORE any conversion or storage write. The
    # Algorithmic Mirror door reaches this as a plain function call with its
    # client-generated slug, so it is covered too.
    _validate_new_slug(session, body.slug)

    logger.info(f"Processing CSV upload for dataset: {body.name}")

    try:
        # Get the field map from the body, in the processor vocabulary: a
        # caller that forwards /infer_columns' answer verbatim (image_url,
        # link_url, embedding, color_assignment, nulls for no match) gets
        # the same dataset as one that translated it — the identity pass
        # below would otherwise see e.g. the `image` column already "mapped"
        # under `image_url`, never map it as the image field, and the
        # dataset would build with every image URL in metadata and no tiles.
        field_map, field_map_changes = normalize_field_map(body.field_map)
        if field_map_changes:
            logger.info(
                f"upload_sheet[{body.slug}]: field_map normalised — "
                + ", ".join(
                    f"{kind} {key}" + (f" → {canonical}" if canonical else "")
                    for kind, key, canonical in field_map_changes
                )
            )

        # Convert CSV string to list of dictionaries
        sheet_data = csv_string_to_dict_list(body.csv_string)

        # Get all column names from the first row
        sheet_columns = sheet_data[0].keys() if sheet_data else []

        # Get all field map values
        field_map_values = field_map.values()

        # Add any columns that are not in the field map to the field map.
        # A column already mapped (as a value) or already claimed as a key
        # is left alone: a column that happens to be CALLED `image` must not
        # overwrite an explicit `image: <other column>` mapping.
        for column in sheet_columns:
            if column in field_map_values or column in field_map:
                continue
            else:
                field_map[column] = column

        # Defensive: the downstream embedder reads `item['text']` per
        # row and silently drops anything that KeyErrors, leaving the
        # dataset with zero objects and a confusing failure in the
        # reducer. If no field maps to `text` after the loop above —
        # which happens when an SDK / agent sends a field_map keyed on
        # the wrong canonical name (e.g. `embedding` instead of
        # `text`) or when /infer_columns returns no usable suggestion
        # — pick the longest-content column as the embedding source
        # so the upload still produces a usable dataset.
        if "text" not in field_map and sheet_columns and sheet_data:
            def _avg_len(col: str) -> float:
                vals = [str(row.get(col, "") or "") for row in sheet_data[:50]]
                return (sum(len(v) for v in vals) / len(vals)) if vals else 0.0

            best = max(sheet_columns, key=_avg_len, default=None)
            if best:
                field_map["text"] = best
                logger.warning(
                    f"upload_sheet[{body.slug}]: no `text` mapping in "
                    f"field_map; falling back to longest-content column "
                    f"{best!r} so embedding has something to chew on."
                )

        # Which engine (ADR-078): an explicit settings.engine on the request
        # wins, then a user / tenant AI Settings pin, then the deployment
        # default — and the Algorithmic Mirror merge (which calls this
        # function directly with its notes marker) always stays on legacy,
        # because its enrichment stages run only there.
        request_overrides = (
            body.settings.model_dump(exclude_none=True) if body.settings else None
        )
        settings_seed = build_dataset_settings_seed(current_user, request_overrides)
        door = UPLOAD_MIRROR if notes == "algorithmic_mirror_dataset" else UPLOAD_SHEET
        decision = _decide_engine_or_422(
            door, request_overrides, settings_seed, label=f"upload_sheet[{body.slug}]"
        )
        if decision.is_v2:
            return _upload_sheet_v2(
                body, sheet_data, field_map, current_user, session,
                request_overrides, notes,
            )

        # Legacy engine. build_dataset_settings_seed merges user.settings
        # (ADR-056 Phase B) with the per-call body.settings (ADR-056 Phase
        # A); the processor's snapshot loop at dataset_processor.py:346-352
        # then fills any remaining keys from system_settings, so the final
        # runtime precedence is: request > user > system. The embedding
        # pair is decided (and refused, 422) HERE — before the CSV is
        # converted and uploaded to object storage, not after.
        settings_seed = apply_engine_decision(settings_seed, decision)
        _decide_embedding_pair_or_422(settings_seed, v2=False)

        logger.info("Converting Data...")
        converted_sheet_data = convert_fields(sheet_data, field_map)

        logger.info("Creating Data Dictionary...")
        csv_string = dict_to_csv_string(converted_sheet_data)

        logger.info("Uploading CSV to Object Storage...")
        upload_success = upload_csv(csv_string, "data/" + body.slug + "/converted_data.csv")

        if not upload_success:
            raise HTTPException(
                status_code=500,
                detail="Failed to upload CSV data to storage"
            )

        # Create dataset record with the current user's ID (settings seed
        # decided above, before the conversion + upload work).
        from sqlalchemy.exc import IntegrityError

        ds = DatasetTable().create_record(
            session,
            name=body.name,
            slug=body.slug,
            description=body.description,
            owner_id=str(current_user.id),
            owner_email=current_user.email,
            public=effective_public(body.public, current_user),
            data_type="csv",
            notes=notes,
            settings=settings_seed,
        )
        try:
            session.flush()
            dataset_id = ds.id
            session.commit()
        except IntegrityError:
            # Two uploads raced for the same slug: the unique index decided.
            session.rollback()
            raise HTTPException(status_code=409, detail="slug already exists")

        logger.info(f"Successfully created dataset: {body.name}")
        # The slug is the client's own (validated above); the id lets a
        # caller poll GET /dataset/{id} without a second lookup.
        return {"status": "success", "slug": body.slug, "dataset_id": dataset_id, "engine": "legacy"}

    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Error processing CSV upload: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Failed to process CSV upload"
        )

@app.post("/infer_columns")
async def infer_columns_endpoint(
    columns: List[str],
    rows: List[Dict[str, str]],
    current_user = Depends(get_current_user),
):
    require_signed_in(current_user)
    try:
        column_mappings = infer_columns(columns, rows)
        return {"column_mappings": column_mappings}
    except Exception as e:
        logger.error(f"infer_columns failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to infer columns")

def infer_columns(column_names, csv_rows):
    from shared.ai_client.settings import get_chat_provider
    ai_provider = get_chat_provider()
    model = get_chat_model()

    # Log which AI provider and model/deployment is being used
    logger.info(f"Using {ai_provider} with model/deployment: {model}")

    target_fields = {
        "embedding": "Textual descriptions or any data suitable for embedding purposes to visualize the dataset entries in space",
        "title": "Main identifier or name for each data point",
        "color_assignment": "Category or value for color-coding groups (e.g., product_type, region)",
        "image_url": "URL to visually represent the data point",
        "link_url": "Web address for additional details",
        "date": "Best representative date for the dataset"
    }

    context = f"""
    Field Purposes:
    - Embedding: {target_fields['embedding']} (e.g., product descriptions, customer feedback, research project abstract)
    - Title: {target_fields['title']} (e.g., item_name, project_title)
    - Color Assignment: {target_fields['color_assignment']} (e.g., category, genre)
    - Image URL: {target_fields['image_url']} (e.g., photo_url, thumbnail)
    - Link URL: {target_fields['link_url']} (e.g., details_url, profile_link)
    - Date: {target_fields['date']} (e.g., created_at, event_date)

    Available CSV Columns:
    {', '.join(column_names)}

    Representative CSV Rows:
    {', '.join([str(row) for row in csv_rows[:3]])}
    """

    prompt = f"""Question: Which CSV columns best match visualization fields for a 2D interactive map?

Context: {context}

1. For 'embedding': Prioritize text columns with descriptive data.
2. For 'title': Choose the most human-readable identifier.
3. For 'color_assignment': Prefer categories or groups.
4. Match URLs and dates to their respective fields.
5. Always respond with a complete JSON object using these 6 keys:
   "embedding", "title", "color_assignment", "image_url", "link_url", "date".
   Use null for any field that has no obvious match.

RESPOND with JSON: {{"embedding": "column1", "title": "column2", ...}}. Use ONLY columns from the context. Answer:"""

    messages = [{"role": "user", "content": prompt}]

    try:
        response_content = get_chat_completion_response(
            model=model,
            messages=messages,
            max_tokens=2000,
            temperature=0.3,
        )

        # Log the response for debugging
        logger.debug(f"Raw response from OpenAI: '{response_content}'")

        if not response_content or response_content.strip() == "":
            logger.warning("Warning: Empty response from OpenAI API")
            # Return default column mapping with null values
            return {
                "embedding": column_names[0] if column_names else None,
                "title": column_names[0] if column_names else None,
                "color_assignment": None,
                "image_url": None,
                "link_url": None,
                "date": None
            }

        # Try to extract JSON if the response contains text before or after the JSON
        try:
            # First attempt direct JSON parsing
            return json.loads(response_content)
        except json.JSONDecodeError:
            # Find JSON-like patterns in the content
            logger.debug("Attempting to extract JSON from response text")
            json_pattern = r'({.*})'
            match = re.search(json_pattern, response_content, re.DOTALL)
            if match:
                json_str = match.group(1)
                logger.debug(f"Extracted JSON: {json_str}")
                return json.loads(json_str)
            else:
                logger.warning("No JSON pattern found in response")
                raise  # Re-raise the original exception

    except Exception as e:
        logger.error(f"Error in infer_columns: {str(e)}")
        traceback.print_exc()
        # Return default mapping with first column as both embedding and title
        return {
            "embedding": column_names[0] if column_names else None,
            "title": column_names[0] if column_names else None,
            "color_assignment": None,
            "image_url": None,
            "link_url": None,
            "date": None
        }

@app.post(
    "/upload/folder",
    dependencies=[Depends(require_upload_method(UPLOAD_FOLDER))],
    status_code=status.HTTP_201_CREATED,
    tags=["uploads"],
    summary="Upload a folder of files to create a dataset",
    description=(
        "Multipart form upload of multiple files (PDF / DOCX / images / "
        "code, depending on OCR_PARSING). Each file becomes one Object."
    ),
)
async def upload_folder(
    files: List[UploadFile] = File(...),
    creation_dates: List[int] = Form(...),
    slug: str = Form(...),
    name: str = Form(...),
    description: str = Form(...),
    public: bool = Form(...),
    # Per-call pipeline overrides (ADR-056 Phase A). Multipart form
    # can't carry a nested object, so we accept a JSON string and parse
    # to PipelineSettings server-side. Validation errors still surface
    # as 422 with field-level paths.
    settings_json: Optional[str] = Form(None),
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    parsed_settings: Optional[PipelineSettings] = None
    if settings_json:
        try:
            parsed_settings = PipelineSettings.model_validate_json(settings_json)
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid settings JSON: {e}",
            )
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required to upload datasets")

    # Shape-check the slug and refuse a taken one before any file is stored.
    _validate_new_slug(session, slug)

    # Check if OCR parsing is enabled for expanded file type support
    ocr_parsing_enabled = os.environ.get("OCR_PARSING", "false").lower() == "true"
    
    if ocr_parsing_enabled:
        # When OCR parsing is enabled, allow every extension in the
        # deployment-wide allowlist. Derived from the shared source of
        # truth so folder upload and live-URL (gdrive/git) ingest accept
        # exactly the same set — previously this was a hand-maintained
        # subset that drifted from the ingest path's SUPPORTED_EXTENSIONS.
        allowed_extensions = SUPPORTED_EXTENSIONS
    else:
        # Default: only PDF and TXT
        allowed_extensions = {".pdf", ".txt"}

    max_bytes = _max_upload_bytes()
    for file in files:
        ext = os.path.splitext(file.filename or "")[1].lower()
        if ext not in allowed_extensions:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File type {ext} not allowed. Allowed types: {', '.join(sorted(allowed_extensions))}"
            )
        # Each file is read whole into memory before it is stored, so the
        # cap is per file (LATENTLAB_MAX_UPLOAD_BYTES, default 200 MB).
        size = _upload_file_size(file)
        if size is not None and size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"File {os.path.basename(file.filename or '')!r} is {size} bytes; "
                    f"this deployment accepts at most {max_bytes} bytes per file."
                ),
            )

    try:
        # Capture everything we need from the request-scoped session BEFORE
        # the (multi-minute) upload below. The session opened by
        # Depends(get_database) holds a Cloud SQL connection that gets
        # dropped while idle during the upload loop — and pool_pre_ping only
        # validates a connection on checkout, not one already held open — so
        # any DB access after the upload on this session fails with
        # "pg8000.exceptions.InterfaceError: network error" (the exact error
        # that left a 759-file upload's bytes in GCS but with no dataset row).
        # build_dataset_settings_seed reads from current_user, so resolve it
        # now while the connection is alive; ORM attribute access later could
        # otherwise lazy-load on the dead session.
        request_overrides = (
            parsed_settings.model_dump(exclude_none=True) if parsed_settings else None
        )
        settings_seed = build_dataset_settings_seed(current_user, request_overrides)
        # Folder uploads run on the legacy engine (no v2 lane — ADR-078): an
        # explicit settings.engine="v2" is a 422 here, before the upload,
        # and a stale AI Settings pin is normalised away so the row can
        # never be flagged v2 and skipped by the legacy poller. Then
        # validate the deployment pair now rather than after a
        # multi-minute upload.
        decision = _decide_engine_or_422(
            UPLOAD_FOLDER, request_overrides, settings_seed, label=f"upload_folder[{slug}]"
        )
        settings_seed = apply_engine_decision(settings_seed, decision)
        _decide_embedding_pair_or_422(settings_seed, v2=False)
        owner_id = str(current_user.id)
        owner_email = current_user.email

        # Upload the files with metadata
        await upload_files_with_metadata(files, creation_dates, slug)

        # Create the dataset record on a FRESH session — the original one's
        # connection is stale after the long upload (see note above).
        folder_path = f"data/{slug}/content/"  # This is where files are stored in object storage
        with next(get_database()) as fresh_session:
            DatasetTable().create_record(
                fresh_session,
                name=name,
                slug=slug,
                description=description,
                owner_id=owner_id,
                owner_email=owner_email,
                public=effective_public(public, current_user),
                data_type="folder",
                folder_path=folder_path,  # Set the folder path to the object-storage path
                settings=settings_seed,
            )
            fresh_session.commit()

        return {"status": "success", "message": "Dataset created successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing upload: {str(e)}")
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process upload"
        )


DEFAULT_MAX_UPLOAD_BYTES = 200 * 1024 * 1024


def _max_upload_bytes() -> int:
    """Largest single file ``POST /upload/folder`` accepts
    (``LATENTLAB_MAX_UPLOAD_BYTES``, default 200 MB)."""
    raw = (os.environ.get("LATENTLAB_MAX_UPLOAD_BYTES") or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_UPLOAD_BYTES
    except ValueError:
        logger.warning(f"LATENTLAB_MAX_UPLOAD_BYTES={raw!r} is not an integer; using the default")
        value = DEFAULT_MAX_UPLOAD_BYTES
    return value if value > 0 else DEFAULT_MAX_UPLOAD_BYTES


def _upload_file_size(file: UploadFile) -> Optional[int]:
    """Bytes in an uploaded file: Starlette's ``size`` when it set one, else
    measured on the spooled file without consuming it."""
    size = getattr(file, "size", None)
    if isinstance(size, int):
        return size
    try:
        handle = file.file
        pos = handle.tell()
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        handle.seek(pos)
        return end
    except Exception:
        return None


def _stored_file_name(filename: Optional[str]) -> str:
    """The object-key leaf for an uploaded file: its base name only, so a
    client-supplied ``../`` or directory can never shape the storage key."""
    leaf = os.path.basename((filename or "").replace("\\", "/")).strip()
    return leaf or "upload"


async def upload_files_with_metadata(
    files: List[UploadFile],
    creation_dates: List[int],
    slug: str
) -> None:
    """Upload files with their creation date metadata."""
    with tqdm(total=len(files), desc="Uploading files", leave=True) as pbar:
        for file, creation_date in zip(files, creation_dates):
            try:
                contents = await file.read()
                creation_date_metadata = {
                    "created": datetime.fromtimestamp(
                        creation_date / 1000.0
                    ).isoformat()
                }

                upload_file(
                    contents,
                    f"data/{slug}/content/{_stored_file_name(file.filename)}",
                    file.content_type,
                    creation_date_metadata,
                )
                pbar.update(1)

            except Exception as e:
                raise Exception(f"Failed to upload file {file.filename}: {str(e)}")




# Returns top 10 most similar objects to query based on cosine similarity of embeddings
class ChatTurn(BaseModel):
    query: str
    answer: str

class QASearchRequest(BaseModel):
    query: str
    chat_history: list[ChatTurn] = []
    # Optional kiosk-mode signal. When "chat", the agent is restricted to
    # document-only tools (no map structure, no view-control) so the
    # chat-only mode differs from the map-augmented full mode only
    # in spatial tooling — document retrieval (semantic + keyword search)
    # is identical across modes. See build_qa_tools() in agentic_qa.py.
    # Omitted / "full" / anything else gets the full tool set (normal
    # non-kiosk path).
    kiosk_mode: Optional[str] = None
    # Which datasets the client currently displays on the map (the primary
    # plus any comparative overlays). Lets overlay-aware tools like
    # find_convergence know the map state. Every id is auth-checked on
    # receipt (same public-or-owner gate as GET /dataset/{id}/data).
    displayed_dataset_ids: Optional[list[int]] = None


def _authorize_displayed_dataset_ids(
    query: "QASearchRequest", primary_id: int, current_user, session: Session
) -> Optional[list[int]]:
    """Auth-check every displayed dataset id the client reported (the primary
    is already checked by the caller). Returns the list to thread through the
    agent, or None when the client didn't send one."""
    if query.displayed_dataset_ids is None:
        return None
    for did in query.displayed_dataset_ids:
        if did != primary_id:
            _require_qa_dataset_access(did, current_user, session)
    return query.displayed_dataset_ids


def _require_qa_dataset_access(id: int, current_user, session: Session):
    """Standard public-or-owner read gate for the Q&A/chat-agent endpoints —
    the same check `GET /dataset/{id}/data` applies (ADR-065). The chat agent
    acts strictly within the calling user's permissions: it can read and
    visually act on exactly the datasets that user could open themselves."""
    dataset = DatasetTable().get_record_by_id(session, id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not dataset.public:
        if not current_user or str(current_user.id) != dataset.owner_id:
            raise HTTPException(
                status_code=401, detail="Unauthorized access to private dataset"
            )
    return dataset


@app.post("/dataset/{id}/qa-search")
def qa_search(
    id: int,
    query: QASearchRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    try:
        logger.debug(f"in qa search endpoint: {query}")
        _require_qa_dataset_access(id, current_user, session)

        # Step 1: Embed the question
        question_embedding_response = get_embedding_response(
            input=query.query, model=get_embedding_model(),
            task_type="RETRIEVAL_QUERY",
        )
        question_embedding = np.array(question_embedding_response).reshape(1, -1)

        logger.debug(f"Question embedding: {question_embedding}")

        # Step 2: Retrieve all embeddings for the objects in the dataset
        dataset = session.query(Object).filter(Object.dataset_id == id).all()

        # Step 3: Calculate cosine similarity and get top 10 objects
        similarities = []
        for obj in dataset:
            obj_embedding = np.array(obj.embedding).reshape(1, -1)
            similarity = cosine_similarity(question_embedding, obj_embedding)[0][0]
            similarities.append((obj, similarity))

        # Sort by similarity and get the top 10 objects
        top_objects = sorted(similarities, key=lambda x: x[1], reverse=True)[:10]

        # Extract the IDs and text content of the top 10 objects
        top_object_ids = [obj.id for obj, _ in top_objects]
        top_object_texts = [obj.text for obj, _ in top_objects]
        logger.info(f"Top object IDs: {top_object_ids}")

        # Step 4: Generate an answer to the question using the context of the top 10 objects
        context = " ".join(top_object_texts)
        prompt = f"Question: {query.query}\n\nContext: {context}\n\n RESPOND in MAX 3 Sentences and ground your answer in the context provided - DO NOT USE EXTERNAL INFORMATION. Answer:"

        messages = []
        for turn in query.chat_history:
            messages.append({"role": "user", "content": turn.query})
            messages.append({"role": "assistant", "content": turn.answer})
        messages.append({"role": "user", "content": prompt})
        answer_response = get_chat_completion_response(
            model=get_chat_model(),
            messages=messages,
            max_tokens=2000,
            temperature=0.5,
        )

        # Step 5: Prepare the sources
        sources = []
        for obj, similarity in top_objects:
            sources.append(
                {
                    "id": obj.id,
                    "title": obj.title,
                    "text": obj.text,
                    "link": normalize_object_link(obj.link),
                    "similarity": similarity,
                }
            )

        # Return the object IDs, generated answer, and sources
        logger.info(f"generated answer: {answer_response}")
        return {
            "top_object_ids": top_object_ids,
            "generated_answer": answer_response,
            "sources": sources,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[qa-search] Error for dataset {id}: {e}")
        raise HTTPException(status_code=500, detail="QA search failed")


@app.post("/dataset/{id}/qa-agent")
def qa_agent(
    id: int,
    query: QASearchRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Agentic Q&A over a dataset (ADR-061, docs/spec-agentic-qa.md).

    The model lists/searches/reads the dataset's documents over multiple
    turns before answering. Returns `generated_answer` + `cited_object_ids`
    (mirroring /qa-search so the map-highlight path is unchanged) plus the
    tool trace, token usage, and resolved model id.
    """
    try:
        _require_qa_dataset_access(id, current_user, session)
        displayed_dataset_ids = _authorize_displayed_dataset_ids(
            query, id, current_user, session
        )
        from agentic_qa import run_agentic_qa

        chat_history = [
            {"query": t.query, "answer": t.answer} for t in query.chat_history
        ]
        result, citations, topic_refs, ui_actions, highlight_object_ids, model_id = run_agentic_qa(
            dataset_id=id,
            query=query.query,
            chat_history=chat_history,
            session=session,
            kiosk_mode=query.kiosk_mode,
            displayed_dataset_ids=displayed_dataset_ids,
            user=current_user,
        )
        cited_object_ids = [c["object_id"] for c in citations]
        return {
            "generated_answer": result.answer,   # contains inline [n] + [[T:n]] markers
            "citations": citations,               # [{n, object_id, title, link}]
            "topic_refs": topic_refs,             # [{n, cluster_id, label, object_ids, centroid}]
            "ui_actions": ui_actions,             # [{type, …params, rationale}]
            "cited_object_ids": cited_object_ids,  # one representative chunk per cited document
            "top_object_ids": highlight_object_ids,  # every sister chunk of cited docs → map highlight
            "tool_trace": result.tool_trace,
            "usage": result.usage,
            "model_id": model_id,
            "stop": result.stop,
            "iterations": result.iterations,
        }
    except NotImplementedError as e:
        raise HTTPException(status_code=501, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[qa-agent] Error for dataset {id}: {e}")
        raise HTTPException(status_code=500, detail="Agentic QA failed")


@app.post("/dataset/{id}/qa-agent-stream")
def qa_agent_stream(
    id: int,
    query: QASearchRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Streaming variant of /qa-agent — returns text/event-stream SSE.

    Events: tool_start, tool_end, text_delta, done, error.
    Returns 501 if the configured provider doesn't support tool use, so
    the client can fall back to the blocking /qa-agent endpoint.
    """
    try:
        _require_qa_dataset_access(id, current_user, session)
        displayed_dataset_ids = _authorize_displayed_dataset_ids(
            query, id, current_user, session
        )
        from shared.ai_client import get_chat_client
        provider = get_chat_client()
        if not provider.supports_tool_use():
            raise HTTPException(status_code=501, detail=(
                f"Provider '{provider.provider_name}' does not support tool use"
            ))
        chat_history = [
            {"query": t.query, "answer": t.answer} for t in query.chat_history
        ]
        from agentic_qa_stream import stream_agentic_qa
        return StreamingResponse(
            stream_agentic_qa(
                dataset_id=id,
                query=query.query,
                chat_history=chat_history,
                session=session,
                kiosk_mode=query.kiosk_mode,
                displayed_dataset_ids=displayed_dataset_ids,
                user=current_user,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[qa-agent-stream] Error for dataset {id}: {e}")
        raise HTTPException(status_code=500, detail="Agentic QA stream failed")


@app.get("/timeseries/{dataset_id}")
def timeseries_embedding(
    dataset_id: int,
    y_axis: str,
    time_window: str = "years",
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    dataset_row = DatasetTable().get_record_by_id(session, dataset_id)
    require_dataset_read_access(dataset_row, current_user)
    if time_window not in ["years", "months"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid time_window value. Must be 'years' or 'months'."
        )

    import serving_v2

    if serving_v2.is_v2_dataset(dataset_row):
        try:
            return serving_v2.timeseries(session, dataset_row, y_axis, time_window)
        except serving_v2.V2SearchNotReady as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    object_table = ObjectTable()

    # Get dataset and all objects
    dataset = object_table.get_record_by_id(session, dataset_id)
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found")

    dataset_objects = object_table.get_objects_by_dataset(session, dataset)
    logger.info(f"Loaded {len(dataset_objects)} objects")

    # Embed y_axis word
    term_embedding = get_word_embeddings(y_axis)

    # Build records for each object
    results = []
    for obj in dataset_objects:
        try:
            embedding = np.array(obj.embedding).reshape(1, -1)
            similarity = cosine_similarity(embedding, [term_embedding])[0][0]

            # Normalize timestamp into year or month
            date = pd.to_datetime(obj.date, errors='coerce')
            if pd.isna(date):
                continue

            if time_window == "years":
                time_group = str(date.year)
            else:
                time_group = date.year + (date.month - 1) / 12  # e.g. 2014.916 for December - fixes frontend rendering issues where x is used as a coordinate
                # time_group = date.to_period('M').strftime('%Y-%m')

            results.append({
                "object_id": obj.id,
                "x": time_group,
                "y": -similarity, # Flip Y so high similarity is on top
                "title": obj.title,
                "group": obj.group,
                "date": obj.date,  # raw date, if needed
                "dataset_id": obj.dataset_id  # ← ADD THIS LINE
            })

        except Exception as e:
            logger.error(f"Error processing object {obj.id}: {e}")

    logger.info(f"Returning {len(results)} time series points")
    return results

# grid lapjv
def get_topic_data(topic_id: int, session: Session):
    """Helper function to get topic data that can be called both as endpoint and internally"""
    import serving_v2

    if serving_v2.is_v2_wire_id(topic_id):
        # v2 topic nodes ride the same wire-id offset as v2 items, so a
        # label click on a v2 dataset lands here with an id >= the offset.
        return serving_v2.get_topic_member_wire_ids(session, topic_id)

    topic_table = TopicTable()
    topic = topic_table.get_record_by_id(session, topic_id)
    return [objects.id for objects in topic.objects]

def get_topic_data_wrapper(topic_id):
    with next(get_database()) as session:
        project_ids = get_topic_data(topic_id, session)
    return topic_id, project_ids

class TopicProjectIdsBody(BaseModel):
    topic_ids: list[int]

@app.post("/dataset/all-topic-project-ids")
def get_all_topics_project_ids(
    data: TopicProjectIdsBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    # The requested topics may span datasets — every touched dataset must
    # be readable by the caller (public passes for anonymous viewers).
    dataset_ids = {
        row[0]
        for row in session.query(Topic.dataset_id)
        .filter(Topic.id.in_(data.topic_ids))
        .distinct()
        .all()
    }
    dataset_table = DatasetTable()
    for ds_id in dataset_ids:
        require_dataset_read_access(
            dataset_table.get_record_by_id(session, ds_id), current_user
        )
    topic_project_ids = {}
    topic_ids = data.topic_ids

    chunk_size = 10
    with multiprocessing.Pool(processes=multiprocessing.cpu_count()) as pool:
        results = pool.map(get_topic_data_wrapper, topic_ids, chunk_size)

    topic_project_ids = {topic_id: project_ids for topic_id, project_ids in results}
    return topic_project_ids

def get_lap_jv_transform_x(
        old_x_center,
        new_x_center
):
    return lambda x: x + (new_x_center - old_x_center)

def get_lap_jv_transform_y(
        old_y_center,
        new_y_center
):
    return lambda x: x + (new_y_center - old_y_center)

'''
    n: the number of possible locations in the grid
    curr_positions: a 2d list where each list i contains the current x, y location of project i
'''
def compute_cost_matrix(n, curr_positions, old_x_center, old_y_center):
    side_length = math.ceil(math.sqrt(n))
    new_x_center = new_y_center = side_length // 2
    dtype = np.float32

    lap_jv_transform_x = get_lap_jv_transform_x(old_x_center, new_x_center)
    lap_jv_transform_y = get_lap_jv_transform_y(old_y_center, new_y_center)

    # Apply transformations to all current positions
    transformed_x = np.array([lap_jv_transform_x(x) for x, _ in curr_positions], dtype=dtype)
    transformed_y = np.array([lap_jv_transform_y(y) for _, y in curr_positions], dtype=dtype)

    # Compute the new grid positions
    i_vals = np.arange(n, dtype=dtype) % side_length  # X-coordinates
    j_vals = np.arange(n, dtype=dtype) // side_length  # Y-coordinates

    # Expand dimensions for broadcasting
    transformed_x = transformed_x[:, np.newaxis]
    transformed_y = transformed_y[:, np.newaxis]

    # Compute squared distances in a vectorized manner
    dx = transformed_x - i_vals - 0.5
    dy = transformed_y - j_vals - 0.5

    # Matrix size: len(curr_positions) x n
    costs = dx**2 + dy**2

    # if you have less projects that locations in the grid
    if costs.shape[0] < costs.shape[1]:
        # If you need to map A vectors to B vectors,
        # derive the square symmetric (A+B) x (A+B) matrix:
        # take the first A rows and columns from A and the remaining [A..A+B] rows and columns from B.
        # Set the A->A and B->B costs to some maximum distance value
        m = len(curr_positions)
        max_cost = costs.max() * 10

        A_plus_B = m + n
        expanded_costs = np.full((A_plus_B, A_plus_B), max_cost)

        # Assign costs to be symmetric for A->B and B->A
        expanded_costs[:m, m:] = costs
        expanded_costs[m:, :m] = costs.T

        costs = expanded_costs

    costs = costs.astype(int)
    return costs

class LapJVBody(BaseModel):
    curr_positions: list[list[float, float]]
    n: int
    old_x_center: float
    old_y_center: float

@app.post("/dataset/{id}/lapjv")
def get_lapjv(
    id: int,
    data: LapJVBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    require_dataset_read_access(
        DatasetTable().get_record_by_id(session, id), current_user
    )
    curr_positions = data.curr_positions
    n = data.n
    old_x_center = data.old_x_center
    old_y_center = data.old_y_center
    assert n >= len(curr_positions), "n must be larger than len(curr_positions)"

    cost_matrix = compute_cost_matrix(n, curr_positions, old_x_center, old_y_center)
    # The assignment matrix by row is row_ind: the value at n-th place is the assigned column index to the n-th row.
    # col_ind is the reverse of row_ind: mapping from columns to row indexes.
    cost, row_ind, col_ind = lap.lapjv(cost_matrix)

    return row_ind.tolist()

def sort_topic_hierarchy(topic_hierarchy_dict, projects_per_topic):
    """
    Recursively sorts the topic hierarchy such that leaves are ordered
    by the number of projects (largest to smallest) for each subtopic.
    """
    def count_projects(topic):
        """ Recursively count the total number of projects under a topic """
        if topic not in topic_hierarchy_dict or not topic_hierarchy_dict[topic]:
            return len(projects_per_topic.get(topic, []))  # If leaf, return its project count

        return sum(count_projects(subtopic) for subtopic in topic_hierarchy_dict[topic])

    def sort_recursively(topic_dict):
        """ Sorts the topic dictionary in-place based on project count """
        for topic, subtopics in topic_dict.items():
            if subtopics:  # If it has subtopics, sort them
                sort_recursively(subtopics)  # Recursively sort children

                # Sort subtopics by their total project count (largest first)
                topic_dict[topic] = dict(
                    sorted(subtopics.items(), key=lambda item: count_projects(item[0]), reverse=True)
                )
    sort_recursively(topic_hierarchy_dict)

class TopicAssignmentBody(BaseModel):
    dataset_ids: list[int]
    branching_factor: int
    leaves_depth: int
    target_dataset_id: int
    removed_topics: list[str]
    added_topics: Dict

@app.post("/dataset/{id}/grid-topic-assignment")
def get_grid_topic_assignment(
    id: int,
    data: TopicAssignmentBody,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset_table = DatasetTable()
    for ds_id in {id, data.target_dataset_id, *data.dataset_ids}:
        require_dataset_read_access(
            dataset_table.get_record_by_id(session, ds_id), current_user
        )
    start_time = time.time()
    dataset_ids = data.dataset_ids
    target_dataset_id = data.target_dataset_id
    branching_factor = data.branching_factor
    leaves_depth = data.leaves_depth
    removed_topics = set(data.removed_topics)
    added_topics = data.added_topics

    # v2 target: the tree comes from the cluster topic set and items are
    # assigned by membership (ADR-078 phase H). Overlaid datasets are not
    # part of a v2 grid (no shared layout to assign them into).
    import serving_v2

    target = dataset_table.get_record_by_id(session, target_dataset_id)
    if serving_v2.is_v2_dataset(target):
        assignment, hierarchy = serving_v2.grid_topic_assignment(
            session, target, branching_factor, leaves_depth, removed_topics, added_topics
        )
        sort_topic_hierarchy(hierarchy, assignment)
        return (assignment, hierarchy)

    # build the topic hierarchy and then remove and add certain topics
    topic_hierarchy = TopicTreeHierarchy(target_dataset_id)
    topic_hierarchy.build_hierarchy(branching_factor, leaves_depth)
    topic_hierarchy.add_topics(added_topics)
    topic_hierarchy.remove_topics(removed_topics)

    # get the leaf topics of the topic hierarchy and then assign each project to a leaf
    topic_hierarchy_dict = topic_hierarchy.get_topic_hierarchy_dict(leaves_depth)
    topics_leaves =  topic_hierarchy.get_nodes_at_depth(leaves_depth)
    projects_topic_assignment = get_projects_topic_assignment(dataset_ids, topics_leaves)
    sort_topic_hierarchy(topic_hierarchy_dict, projects_topic_assignment)
    end_time = time.time()
    logger.info(f"grid-topic-assignment time: {((end_time - start_time)/60):.2f} minutes")

    return (projects_topic_assignment, topic_hierarchy_dict)


# ////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
# / Home Page API Routes #/



# ////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////

# NEW ENDPOINT: Live folder dataset

def _resolve_live_folders_root(session: Session) -> tuple[str, bool]:
    """Resolve the live-folder browse root and whether it is editable.

    Path semantics live in app_server/live_folder_browse.py (unit-tested
    without main.py's dependency graph); this wrapper adds the
    SystemSettings lookup and the 404 contract the upload page probes to
    decide whether to show the Live Folder tab.
    """
    row = session.query(SystemSettings).filter(SystemSettings.id == 1).first()
    override = ((row.settings or {}) if row else {}).get("datasets_path")
    resolved = live_folder_browse.resolve_root(
        os.getenv("DATASETS_PATH"),
        override,
        os.path.exists(live_folder_browse.DOCKER_MOUNT),
    )
    if resolved is None:
        raise HTTPException(
            status_code=404,
            detail="Live folder feature not configured: DATASETS_PATH environment variable not set"
        )
    return resolved


def _ensure_within(root: str, candidate: str) -> str:
    """Resolve candidate and reject it unless it is root or inside root."""
    try:
        return live_folder_browse.ensure_within(root, candidate)
    except live_folder_browse.PathOutsideRootError:
        raise HTTPException(
            status_code=403,
            detail="Access denied - path outside the datasets directory"
        )


def _live_folder_breadcrumbs(root: str, current: str, free_nav: bool) -> list:
    host_root = (os.getenv("DATASETS_PATH") or "").rstrip("/")
    return live_folder_browse.breadcrumbs_for(
        root, current, free_nav,
        host_root_label=os.path.basename(host_root) or "Datasets",
    )


@app.get("/live-folders")
async def get_available_live_folders(
    path: Optional[str] = None,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Browse server-side folders for live-folder datasets.

    Without `path`, lists the configured root (starting) directory.
    With `path`, lists that directory instead — free navigation across
    the machine in native/Electron mode, confined to the read-only
    mount in Docker.
    """
    # Browsing the server's directories is for people creating datasets,
    # never for an anonymous visitor.
    require_signed_in(current_user)
    root, editable = _resolve_live_folders_root(session)

    if not os.path.isdir(root):
        raise HTTPException(
            status_code=404,
            detail=f"Datasets path not found: {root}"
        )

    if path:
        current = os.path.realpath(os.path.expanduser(path))
        if not editable:
            current = _ensure_within(root, current)
        if not os.path.isdir(current):
            raise HTTPException(status_code=404, detail=f"Folder not found: {current}")
    else:
        current = root

    try:
        folders = live_folder_browse.list_subfolders(current)
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"Permission denied: {current}")
    except Exception as e:
        logger.error(f"live-folders: error reading {current}: {e}")
        raise HTTPException(
            status_code=500,
            detail="Error reading mounted datasets"
        )

    return {
        "folders": folders,
        "current_path": current,
        "root_path": root,
        "editable": editable,
        "breadcrumbs": _live_folder_breadcrumbs(root, current, editable),
    }


class UpdateLiveFolderRootRequest(BaseModel):
    path: str


@app.patch("/live-folders/root")
async def update_live_folders_root(
    body: UpdateLiveFolderRootRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Persist a new starting folder for the live-folder picker.

    Only available in native (Electron) mode — in Docker the root is a
    read-only bind mount fixed at container start. The value is stored
    in SystemSettings under `datasets_path` and overrides the
    DATASETS_PATH env var until cleared.
    """
    # Deployment-wide setting (it moves every user's picker): admin only.
    require_admin_user(current_user)

    _root, editable = _resolve_live_folders_root(session)
    if not editable:
        raise HTTPException(
            status_code=409,
            detail="The datasets root is fixed by the Docker mount; change DATASETS_PATH and restart instead."
        )

    new_root = os.path.realpath(os.path.expandvars(os.path.expanduser(body.path.strip())))
    if not os.path.isdir(new_root):
        raise HTTPException(status_code=400, detail=f"Not a directory: {new_root}")

    row = session.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if row is None:
        row = SystemSettings(id=1, settings={}, updated_at=datetime.utcnow())
        session.add(row)
    settings = dict(row.settings or {})
    settings["datasets_path"] = new_root
    row.settings = settings
    row.updated_at = datetime.utcnow()
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(row, "settings")
    session.commit()

    from shared.ai_client.settings import invalidate_cache
    invalidate_cache()

    return {"root_path": new_root}


def _start_v2_live_source(session: Session, ds) -> None:
    """Put a freshly created v2 live dataset to work: freeze its embedding
    space, create its v2 source row and enqueue the initial sync (a worker
    clones / walks and ingests through the diff engine; finalize flips the
    status to complete, after which the watcher ticks it). Shared by the
    live-URL door and the local live-folder door (ADR-081 phase 4). On
    failure the row is marked 'error' — never left as a ghost on
    'processing' that no worker will advance — and the exception
    propagates."""
    from shared.database.v2.models import Source as V2Source
    from shared.ingest import ensure_primary_space
    from shared.jobs import enqueue as enqueue_job
    from shared.live_sources import v2_source_config

    ds.status = "processing"
    session.commit()
    try:
        ensure_primary_space(session, ds.id, ds.settings or {})
        session.add(
            V2Source(
                dataset_id=ds.id,
                adapter_type=ds.source_type,
                config=v2_source_config(ds.source_type),
            )
        )
        session.commit()
        enqueue_job(
            session,
            "source_sync",
            dataset_id=ds.id,
            payload={"dataset_id": ds.id},
            key_inputs={"dataset_id": ds.id, "kind": "source_sync"},
            force=True,
        )
    except Exception:
        session.rollback()
        try:
            ds.status = "error"
            session.commit()
        except Exception:
            logger.exception(
                f"could not mark dataset {ds.id} as error after failed v2 setup"
            )
        raise


class CreateLiveDatasetRequest(BaseModel):
    name: str
    slug: str = ""
    description: str = ""
    public: bool = False
    # Absolute path as returned by GET /live-folders (preferred).
    folder_path: Optional[str] = None
    # Legacy: folder name joined onto the root (pre-navigation clients).
    folder_name: Optional[str] = None

@app.post(
    "/create-live-dataset",
    dependencies=[Depends(require_upload_method(UPLOAD_LIVE_FOLDER))],
)
async def create_live_dataset(
    body: CreateLiveDatasetRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Create a live dataset that monitors a local folder for changes."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    root, editable = _resolve_live_folders_root(session)

    if body.folder_path:
        folder_path = os.path.realpath(os.path.expanduser(body.folder_path))
        if not editable:
            # Docker: whatever the picker navigated to must stay inside
            # the mount. Native mode mirrors the picker's free navigation.
            folder_path = _ensure_within(root, folder_path)
    elif body.folder_name:
        folder_path = _ensure_within(root, os.path.join(root, body.folder_name))
    else:
        raise HTTPException(status_code=422, detail="folder_path is required")

    if not os.path.isdir(folder_path):
        raise HTTPException(
            status_code=404,
            detail=f"Folder not found: {folder_path}"
        )

    # Which engine (ADR-081 phase 4): this door follows the deployment
    # default. On v2 the folder becomes a `folder` live source — the same
    # dataset the live-URL door creates for source_type="folder" (manifest
    # sync, diff engine, documents, images, metadata). That needs the path
    # on the folder-source allowlist (LATENTLAB_LOCAL_FOLDER_ROOTS, falling
    # back to DATASETS_PATH); a folder outside it — a Docker mount path the
    # allowlist does not name, a free-navigation pick elsewhere on the
    # machine — stays on the legacy watcher, with the reason logged.
    settings_seed = build_dataset_settings_seed(current_user, None)
    decision = _decide_engine_or_422(
        UPLOAD_LIVE_FOLDER, None, settings_seed, label="create_live_dataset"
    )
    if decision.is_v2:
        from shared.live_sources import resolve_local_folder

        try:
            v2_path = resolve_local_folder(folder_path)
        except ValueError as exc:
            v2_path = None
            logger.info(
                f"create_live_dataset: engine=legacy for {folder_path!r} "
                f"(not a permitted v2 folder source: {exc})"
            )
        if v2_path is not None:
            created = await create_live_url_dataset(
                CreateLiveUrlDatasetRequest(
                    name=body.name,
                    source_url=v2_path,
                    source_type="folder",
                    description=body.description,
                    public=body.public,
                    settings=PipelineSettings(engine="v2"),
                ),
                current_user,
                session,
            )
            return {
                "status": "success",
                "message": "Live dataset created successfully",
                "dataset_id": created.get("dataset_id"),
                "slug": created.get("slug"),
            }

    # Legacy engine: the deployment pair is the one this dataset will embed
    # with — refuse now if it cannot embed at all.
    _decide_embedding_pair_or_422(None, v2=False)

    try:
        DatasetTable().create_record(
            session,
            name=body.name,
            slug=generate_dataset_slug(),
            description=body.description,
            owner_id=str(current_user.id),
            owner_email=current_user.email,
            public=effective_public(body.public, current_user),
            data_type="live_folder",  # New data type
            folder_path=folder_path,   # Local mounted path
        )
        session.commit()

        return {"status": "success", "message": "Live dataset created successfully"}

    except Exception as e:
        session.rollback()
        logger.error(f"create_live_dataset: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to create live dataset"
        )

# ---------------------------------------------------------------------------
# URL-sourced live folder datasets — see ADR-052.
# Source-type-agnostic: today only "git" is registered, but the same
# create/webhook endpoints accept any registered LiveSourceAdapter.
# ---------------------------------------------------------------------------

class CreateLiveUrlDatasetRequest(BaseModel):
    name: str
    source_url: str
    # Defaults to "git" for backwards compatibility with the original
    # endpoint; clients can pick any source_type registered in
    # `shared.live_sources`.
    source_type: str = "git"
    source_ref: str = "main"
    description: str = ""
    public: bool = False
    # Plaintext access token (e.g. GitHub PAT). Encrypted before
    # persistence via shared.auth.crypto; never echoed back in any GET
    # response. Leave None for public sources.
    auth_token: Optional[str] = None
    sync_interval_seconds: Optional[int] = None
    # Per-call pipeline overrides (ADR-056 Phase A). See CSVUploadBody.
    settings: Optional["PipelineSettings"] = None


@app.get("/live-source-types")
async def list_live_source_types():
    """Expose registered URL-source adapters so the UI can populate a picker."""
    from shared.live_sources import all_source_specs
    return {
        "source_types": [
            {
                "source_type": s.source_type,
                "label": s.label,
                "description": s.description,
                "default_sync_interval_seconds": s.default_sync_interval_seconds,
                "supports_webhooks": s.supports_webhooks,
                "materialises_on_disk": s.materialises_on_disk,
            }
            for s in all_source_specs()
        ]
    }


@app.post(
    "/create-live-url-dataset",
    # Per source_type: the local `folder` adapter is the live-folder door
    # (open on filescape/Electron); git, gdrive, ... are the live-url door.
    dependencies=[Depends(require_live_source_method)],
    tags=["uploads"],
    summary="Create a live URL dataset (today: git source)",
    description=(
        "Creates a dataset whose objects sync from a remote URL. "
        "For source_type='git', the processing server clones "
        "source_url at source_ref and reflects upstream changes "
        "incrementally. See ADR-052."
    ),
)
async def create_live_url_dataset(
    body: CreateLiveUrlDatasetRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Create a live dataset that follows a remote URL source.

    The concrete behavior is supplied by a `LiveSourceAdapter`
    registered for `body.source_type`. For `source_type="git"` the
    processing server clones the repo into a per-dataset working tree
    and reconciles changes on every poll/webhook tick. Future adapters
    (http_json, atom_feed, …) plug in via the same endpoint by
    registering with `shared.live_sources.register_source`.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    from shared.live_sources import (
        get_source_spec,
        generate_webhook_secret,
        working_tree_path,
    )

    spec = get_source_spec(body.source_type)
    if spec is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown source_type: {body.source_type!r}",
        )

    src = (body.source_url or "").strip() or str(spec.extra.get("default_source_url") or "")
    if spec.extra.get("local_path_source"):
        # The "url" is a server-local path. Which paths may be watched is
        # a deployment decision — validate against the allowlist NOW so a
        # user can never point a dataset at an arbitrary server path.
        from shared.live_sources import resolve_local_folder

        try:
            src = resolve_local_folder(src)
        except ValueError as e:
            raise HTTPException(status_code=403, detail=str(e))
        if spec.extra.get("apple_mail"):
            # ADR-082: the Mac user's own Mail store. Say what is wrong NOW
            # (not on a Mac, Mail never set up, or — the usual one — macOS
            # has not been told this app may read it) rather than create a
            # dataset whose first sync fails.
            from shared.live_sources import APPLE_MAIL_ACCESS_HELP, apple_mail_store

            import sys as _sys

            if _sys.platform != "darwin":
                raise HTTPException(
                    status_code=400, detail="Apple Mail datasets are available on macOS only."
                )
            try:
                apple_mail_store(src)
            except PermissionError:
                raise HTTPException(status_code=403, detail=APPLE_MAIL_ACCESS_HELP)
            except (FileNotFoundError, NotADirectoryError) as e:
                raise HTTPException(status_code=400, detail=str(e))
        elif not os.path.isdir(src):
            raise HTTPException(
                status_code=400, detail=f"Not a directory: {src}"
            )
    elif not src.startswith("https://"):
        raise HTTPException(
            status_code=400,
            detail="source_url must be https://",
        )

    interval = body.sync_interval_seconds or spec.default_sync_interval_seconds
    webhook_secret = generate_webhook_secret() if spec.supports_webhooks else None

    try:
        request_overrides = body.settings.model_dump(exclude_none=True) if body.settings else None
        if spec.extra.get("v2_only"):
            # A source with no legacy lane (Apple Mail): the dataset is a
            # v2 dataset whatever the deployment default or a user pin
            # says; an explicit `legacy` cannot be honoured.
            if (request_overrides or {}).get("engine") == "legacy":
                raise HTTPException(
                    status_code=422,
                    detail=f"{spec.label} datasets run on the v2 engine only; omit settings.engine.",
                )
            request_overrides = {**(request_overrides or {}), "engine": "v2"}
        if spec.extra.get("apple_mail"):
            # A mail map starts as the newest messages and grows until it
            # holds the whole store (the adapter's backfill). Laid out and
            # labelled from the first tranche alone it would describe only
            # recent mail, so the layout and labels the drift trigger
            # rebuilds as it grows are promoted — unless the request says no.
            request_overrides = {"auto_promote": True, **(request_overrides or {})}
        settings_seed = build_dataset_settings_seed(current_user, request_overrides)
        # Which engine (ADR-078): live URL sources reach v2 only on an
        # explicit ask (request or AI Settings pin) — the deployment default
        # leaves them on legacy, because the v2 sync skips binary files,
        # frontmatter dates and author chunks. The seed then carries the
        # decided engine, which the v2 branch below keys on.
        decision = _decide_engine_or_422(
            UPLOAD_LIVE_URL,
            request_overrides,
            settings_seed,
            label=f"create_live_url_dataset[{body.source_type}]",
            source_type=body.source_type,
        )
        settings_seed = apply_engine_decision(settings_seed, decision)
        # Decide the embedding pair before the row exists (stamped into a
        # v2 seed; the deployment pair validated for the legacy engine).
        _decide_embedding_pair_or_422(settings_seed, v2=decision.is_v2)
        ds = DatasetTable().create_record(
            session,
            name=body.name,
            slug=generate_dataset_slug(),
            description=body.description,
            owner_id=str(current_user.id),
            owner_email=current_user.email,
            public=effective_public(body.public, current_user),
            data_type="live_folder",
            source_type=body.source_type,
            source_url=src,
            source_ref=body.source_ref,
            sync_interval_seconds=interval,
            auth_secret_ciphertext=(
                crypto_encrypt(body.auth_token) if body.auth_token else None
            ),
            webhook_secret=webhook_secret,
            settings=settings_seed,
        )
        session.flush()
        if spec.extra.get("local_path_source"):
            # The watched folder IS the on-disk root (validated above);
            # nothing is materialised for this adapter.
            ds.folder_path = src
        elif spec.materialises_on_disk:
            # `folder_path` is the on-disk root the ingestion code reads.
            ds.folder_path = working_tree_path(ds.id)
        session.commit()
        session.refresh(ds)

        # Backend redesign (ADR-069): a v2-engine live dataset never enters
        # the legacy pending poller. Freeze its embedding space, create its
        # v2 source row, and enqueue the initial sync — a worker clones and
        # ingests via the diff engine; finalize flips status to complete,
        # after which the watcher ticks it (each tick enqueues a sync job).
        if (ds.settings or {}).get("engine") == "v2":
            _start_v2_live_source(session, ds)

        response = {
            "status": "success",
            "dataset_id": ds.id,
            "slug": ds.slug,
            "source_type": ds.source_type,
        }
        if webhook_secret:
            response["webhook_secret"] = webhook_secret
            response["webhook_path"] = f"/webhooks/source/{ds.id}"
        return response
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"create_live_url_dataset[{body.source_type}]: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to create live URL dataset",
        )


class PatchLiveSourceRequest(BaseModel):
    source_ref: Optional[str] = None
    sync_interval_seconds: Optional[int] = None
    # New plaintext token: encrypted server-side and stored as
    # auth_secret_ciphertext. Empty string clears the stored token; None
    # leaves it untouched.
    auth_token: Optional[str] = None
    # ADR-059: owner-controlled pause for the live source. None = no
    # change. Reprocess intentionally still works on paused datasets;
    # only auto-tick / webhook / sync-now are gated.
    sync_paused: Optional[bool] = None
    # ADR-059: file-extension exclusion list. None = no change.
    # `[]` (empty list) clears any existing exclusions. Otherwise the
    # list is normalized (lowercased, leading-dot, dedup, sorted) by
    # PipelineSettings before being written into dataset.settings.
    exclude_extensions: Optional[List[str]] = None


def _require_owner_of_live_dataset(
    dataset_id: int,
    current_user,
    session: Session,
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")
    dataset = DatasetTable().get_record_by_id(session, dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if str(current_user.id) != str(dataset.owner_id):
        raise HTTPException(status_code=403, detail="Only the dataset owner can manage the live source")
    if dataset.data_type != "live_folder" or not dataset.source_type:
        raise HTTPException(status_code=400, detail="Dataset has no live URL source")
    return dataset


@app.get(
    "/dataset/{id}/source",
    tags=["uploads"],
    summary="Read a dataset's live URL source configuration",
    description=(
        "Returns the URL-source metadata for a `data_type=live_folder` "
        "dataset (source_type, source_url, source_ref, last_synced_at, "
        "last_synced_sha, sync_interval_seconds, has_auth_token, "
        "webhook_path). The auth token itself and the webhook secret are "
        "never returned — both are write-only. Rotate either by PATCHing "
        "or via POST /dataset/{id}/source/rotate-webhook-secret."
    ),
)
def get_dataset_source(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset = _require_owner_of_live_dataset(id, current_user, session)
    from shared.live_sources import get_source_spec

    spec = get_source_spec(dataset.source_type)
    return {
        "dataset_id": dataset.id,
        "source_type": dataset.source_type,
        "source_url": dataset.source_url,
        "source_ref": dataset.source_ref,
        "last_synced_at": dataset.last_synced_at.isoformat() if dataset.last_synced_at else None,
        "last_synced_sha": dataset.last_synced_sha,
        "sync_interval_seconds": dataset.sync_interval_seconds,
        "has_auth_token": bool(dataset.auth_secret_ciphertext),
        "supports_webhooks": bool(spec and spec.supports_webhooks),
        "webhook_path": (
            f"/webhooks/source/{dataset.id}" if spec and spec.supports_webhooks and dataset.webhook_secret else None
        ),
        # ADR-059 fields:
        "sync_paused": bool(dataset.sync_paused),
        "exclude_extensions": (dataset.settings or {}).get("exclude_extensions") or [],
    }


@app.post(
    "/dataset/{id}/sync-now",
    tags=["uploads"],
    summary="Force an immediate sync for a live URL dataset",
    description=(
        "Asks the processing server to run the source adapter's "
        "`fetch_changes` on the next main-loop tick (~2s) instead of "
        "waiting for the dataset's `sync_interval_seconds`. Best-effort: "
        "if the processing server is unreachable, the next periodic "
        "poll still picks up changes. Owner-only."
    ),
)
def force_sync_dataset(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset = _require_owner_of_live_dataset(id, current_user, session)
    # ADR-059: sync-now is incoherent on a paused dataset. Returning 409
    # rather than silently succeeding so the UI / caller knows pause must
    # be lifted first. Reprocess intentionally bypasses pause; sync-now
    # does not.
    if bool(dataset.sync_paused):
        raise HTTPException(
            status_code=409,
            detail="Dataset is paused; resume before forcing a sync.",
        )
    proc_url = os.environ.get("PROCESSING_SERVER_URL", "http://processing-server:8766")
    dispatched = False
    try:
        resp = requests.post(
            f"{proc_url}/sync-now/{dataset.id}", timeout=5, headers=_internal_headers()
        )
        dispatched = resp.status_code == 200
    except Exception as e:
        logger.warning(f"sync-now[{dataset.id}]: failed to notify processor: {e}")
    return {
        "status": "queued",
        "dataset_id": dataset.id,
        "dispatched": dispatched,
        "last_synced_at": dataset.last_synced_at.isoformat() if dataset.last_synced_at else None,
    }


@app.patch(
    "/dataset/{id}/source",
    tags=["uploads"],
    summary="Edit a dataset's live URL source configuration",
    description=(
        "Mutates the live-source fields stored as top-level columns on "
        "`dataset` (which `PATCH /dataset/{id}/settings` does not touch). "
        "Accepts any subset of `source_ref`, `sync_interval_seconds`, "
        "`auth_token`. Changing `source_ref` enqueues an immediate "
        "resync so the working tree reflects the new ref. `auth_token` "
        "is encrypted at rest; empty string clears it. `source_type` "
        "and `source_url` are immutable — recreate the dataset instead."
    ),
)
def patch_dataset_source(
    id: int,
    body: PatchLiveSourceRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset = _require_owner_of_live_dataset(id, current_user, session)
    updates: dict = {}
    if body.source_ref is not None:
        ref = body.source_ref.strip()
        if not ref:
            raise HTTPException(status_code=400, detail="source_ref cannot be empty")
        updates["source_ref"] = ref
    if body.sync_interval_seconds is not None:
        if body.sync_interval_seconds < 30:
            raise HTTPException(status_code=400, detail="sync_interval_seconds must be >= 30")
        updates["sync_interval_seconds"] = body.sync_interval_seconds
    if body.auth_token is not None:
        # Explicit empty string clears it; any other value re-encrypts.
        updates["auth_secret_ciphertext"] = (
            crypto_encrypt(body.auth_token) if body.auth_token else None
        )
    if body.sync_paused is not None:
        updates["sync_paused"] = bool(body.sync_paused)
    if body.exclude_extensions is not None:
        # Run through PipelineSettings to apply the canonical normalizer
        # (lowercase, leading-dot, dedup, sort, reject non-strings).
        normalized = PipelineSettings(
            exclude_extensions=body.exclude_extensions
        ).exclude_extensions
        new_settings = dict(dataset.settings or {})
        if normalized:
            new_settings["exclude_extensions"] = normalized
        else:
            # Empty list clears the key entirely (so a future read sees
            # "not set" rather than "set to empty list").
            new_settings.pop("exclude_extensions", None)
        updates["settings"] = new_settings

    if not updates:
        raise HTTPException(status_code=400, detail="No editable fields provided")

    DatasetTable().update_record(session, dataset, **updates)
    session.commit()
    session.refresh(dataset)

    ref_changed = "source_ref" in updates
    if ref_changed:
        proc_url = os.environ.get("PROCESSING_SERVER_URL", "http://processing-server:8766")
        try:
            requests.post(
                f"{proc_url}/sync-now/{dataset.id}", timeout=5, headers=_internal_headers()
            )
        except Exception as e:
            logger.warning(f"patch_source[{dataset.id}]: failed to enqueue resync: {e}")

    return {
        "dataset_id": dataset.id,
        "source_ref": dataset.source_ref,
        "sync_interval_seconds": dataset.sync_interval_seconds,
        "has_auth_token": bool(dataset.auth_secret_ciphertext),
        "sync_paused": bool(dataset.sync_paused),
        "exclude_extensions": (dataset.settings or {}).get("exclude_extensions") or [],
        "resync_enqueued": ref_changed,
    }


@app.post(
    "/dataset/{id}/source/rotate-webhook-secret",
    tags=["uploads"],
    summary="Rotate a dataset's webhook HMAC secret",
    description=(
        "Mints a fresh `webhook_secret`, persists it, and returns it "
        "once. The old secret stops verifying immediately — paste the "
        "new value into the source's webhook configuration before the "
        "next push. Only valid for adapters whose "
        "`LiveSourceSpec.supports_webhooks` is True."
    ),
)
def rotate_webhook_secret(
    id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    dataset = _require_owner_of_live_dataset(id, current_user, session)
    from shared.live_sources import get_source_spec, generate_webhook_secret

    spec = get_source_spec(dataset.source_type)
    if not spec or not spec.supports_webhooks:
        raise HTTPException(
            status_code=400,
            detail=f"source_type={dataset.source_type!r} does not support webhooks",
        )

    new_secret = generate_webhook_secret()
    DatasetTable().update_record(session, dataset, webhook_secret=new_secret)
    session.commit()
    return {
        "dataset_id": dataset.id,
        "webhook_secret": new_secret,
        "webhook_path": f"/webhooks/source/{dataset.id}",
    }


@app.post("/webhooks/source/{dataset_id}")
async def live_source_webhook(
    dataset_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    """Generic webhook receiver for any URL-sourced dataset.

    Verifies an HMAC-SHA256 signature against the dataset's
    `webhook_secret` and pings the processing server to sync now.
    Adapters define their own sender-specific event filtering — the
    git adapter restricts to GitHub `push` events on the configured
    branch; other adapters can be more permissive.
    """
    import hmac
    import hashlib as _hashlib

    dataset = DatasetTable().get_record_by_id(session, dataset_id)
    if not dataset or not dataset.source_type or not dataset.webhook_secret:
        raise HTTPException(status_code=404, detail="No webhook configured")

    raw = await request.body()
    # Accept GitHub-style `X-Hub-Signature-256` (used by git source) or
    # a generic `X-Source-Signature-256` header for non-GitHub adapters.
    sig = (
        request.headers.get("X-Hub-Signature-256")
        or request.headers.get("X-Source-Signature-256")
        or ""
    )
    if not sig.startswith("sha256="):
        raise HTTPException(status_code=401, detail="Missing or invalid signature")
    expected = (
        "sha256="
        + hmac.new(
            dataset.webhook_secret.encode("utf-8"),
            raw,
            _hashlib.sha256,
        ).hexdigest()
    )
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=401, detail="Bad signature")

    # ADR-059: a paused dataset still verifies the signature (so we
    # don't become a free oracle for attackers) but drops the
    # triggered sync. Pushes that land during pause are NOT queued —
    # the next normal tick after resume reconciles against the
    # upstream HEAD via the adapter's regular diff path.
    if bool(dataset.sync_paused):
        logger.info(
            f"webhook[{dataset_id}]: ignored, sync_paused=true"
        )
        return {"status": "ignored", "reason": "paused"}

    # Adapter-specific event filtering. For git/GitHub: ignore pings,
    # ignore non-push events, ignore pushes to other refs.
    if dataset.source_type == "git":
        event = request.headers.get("X-GitHub-Event", "")
        if event == "ping":
            return {"status": "pong"}
        if event and event != "push":
            return {"status": "ignored", "event": event}
        try:
            body_json = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body_json = {}
        ref = body_json.get("ref", "")
        expected_ref = f"refs/heads/{dataset.source_ref or 'main'}"
        if ref and ref != expected_ref:
            return {"status": "ignored", "ref": ref}

    # Notify the processing server to sync now. Best-effort — if the
    # processor is unreachable, the next periodic poll picks it up.
    proc_url = os.environ.get(
        "PROCESSING_SERVER_URL", "http://processing-server:8766"
    )
    try:
        resp = requests.post(
            f"{proc_url}/sync-now/{dataset_id}", timeout=5, headers=_internal_headers()
        )
        return {"status": "ok", "dispatched": resp.status_code == 200}
    except Exception as e:
        logger.warning(f"webhook[{dataset_id}]: failed to notify processor: {e}")
        return {"status": "ok", "dispatched": False}


# Back-compat shim: route the old git-specific webhook URL into the
# generic handler. Lets users keep their existing GitHub webhook
# configuration after the rename.
@app.post("/webhooks/git/{dataset_id}")
async def github_webhook_compat(
    dataset_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    return await live_source_webhook(dataset_id, request, session)


@app.get("/dataset/{dataset_id}/file/{object_id}")
async def download_live_folder_file(
    dataset_id: int,
    object_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Download a file from a live folder dataset"""
    try:
        # Get the dataset
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_id(session, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # Check access permissions
        if not dataset.public:
            if not current_user or str(current_user.id) != dataset.owner_id:
                raise HTTPException(status_code=403, detail="Access denied")

        # Check if it's a live folder dataset with local file
        if dataset.data_type != "live_folder":
            raise HTTPException(status_code=400, detail="File serving only available for live folder datasets")

        import serving_v2

        if serving_v2.is_v2_dataset(dataset):
            link = serving_v2.get_item_link(session, dataset_id, object_id)
            if not link:
                raise HTTPException(status_code=404, detail="File not found")
            if not link.startswith("file://"):
                raise HTTPException(status_code=404, detail="No local file available")
            return _serve_local_file_link(link, dataset)

        # Get the object
        object_table = ObjectTable()
        obj = object_table.get_object_by_id_short(session, object_id)
        if not obj or obj.dataset_id != dataset_id:
            raise HTTPException(status_code=404, detail="File not found")

        if not obj.link or not obj.link.startswith("file://"):
            raise HTTPException(status_code=404, detail="No local file available")

        # Extract file path
        file_path = obj.link[7:]  # Remove 'file://' prefix

        # Links store HOST paths; in Docker the folder is readable at the
        # /app/datasets mount instead, so translate the prefix (same
        # convention as the processing server's path conversion).
        host_datasets = os.getenv("DATASETS_PATH", "")
        if host_datasets and os.path.exists("/app/datasets") and file_path.startswith(host_datasets):
            file_path = file_path.replace(host_datasets, "/app/datasets", 1)

        # Security check - ensure file is within dataset folder.
        # commonpath (not startswith) so a sibling like /data/foobar can't
        # pass as inside /data/foo.
        dataset_folder = os.path.realpath(dataset.folder_path)
        requested_file = os.path.realpath(file_path)

        try:
            contained = os.path.commonpath([dataset_folder, requested_file]) == dataset_folder
        except ValueError:
            contained = False
        if not contained:
            raise HTTPException(status_code=403, detail="Access denied - file outside dataset folder")

        # Verify file exists
        if not os.path.isfile(requested_file):
            raise HTTPException(status_code=404, detail="File not found on disk")

        # Determine content type
        import mimetypes
        content_type, _ = mimetypes.guess_type(requested_file)
        if not content_type:
            content_type = "application/octet-stream"

        # Return file
        return FileResponse(
            requested_file,
            media_type=content_type,
            filename=os.path.basename(requested_file)
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving file for object {object_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@app.get("/dataset/{dataset_slug}/local-file/{path:path}")
async def serve_local_file_by_path(
    dataset_slug: str,
    path: str,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Serve local files from live folder datasets by relative path"""
    try:
        # Get the dataset
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # Check access permissions
        if not dataset.public:
            if not current_user or str(current_user.id) != dataset.owner_id:
                raise HTTPException(status_code=403, detail="Access denied")

        # Check if it's a live folder dataset
        if dataset.data_type != "live_folder":
            raise HTTPException(status_code=400, detail="Local file serving only available for live folder datasets")

        if not dataset.folder_path:
            raise HTTPException(status_code=400, detail="No folder path configured for dataset")

        # Security check - ensure file is within dataset folder.
        # commonpath (not startswith) so a sibling like /data/foobar can't
        # pass as inside /data/foo.
        dataset_folder = os.path.realpath(dataset.folder_path)
        requested_file = os.path.realpath(os.path.join(dataset_folder, path))

        try:
            contained = os.path.commonpath([dataset_folder, requested_file]) == dataset_folder
        except ValueError:
            contained = False
        if not contained:
            raise HTTPException(status_code=403, detail="Access denied - file outside dataset folder")

        # Verify file exists
        if not os.path.isfile(requested_file):
            raise HTTPException(status_code=404, detail="File not found")

        # Determine content type
        import mimetypes
        content_type, _ = mimetypes.guess_type(requested_file)
        if not content_type:
            content_type = "application/octet-stream"

        # Return file
        return FileResponse(
            requested_file,
            media_type=content_type,
            filename=os.path.basename(requested_file)
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving local file {path} for dataset {dataset_slug}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

# FastAPI endpoint that returns the processing server status
@app.get("/processing-status")
async def get_processing_status(current_user = Depends(get_current_user)):
    """Get the current status of the parallel dataset processor"""
    require_signed_in(current_user)
    try:
        # Connect to the processing server websocket to get status
        websocket_host = os.getenv("WEBSOCKET_SERVER_HOST", "localhost")
        websocket_port = int(os.getenv("WEBSOCKET_SERVER_PORT", 8765))
        websocket_url = f"ws://{websocket_host}:{websocket_port}"

        from shared.auth.ws_token import mint_ws_control_token

        async with websockets.connect(websocket_url) as websocket:
            # Request processor status (server-to-server, service identity)
            await websocket.send(json.dumps({
                "type": "getProcessorStatus",
                "token": mint_ws_control_token("service:app-server"),
            }))

            # Wait for response
            response = await websocket.recv()
            response_data = json.loads(response)

            # Check if this is the status response we want
            if response_data.startswith("Received:"):
                # Get the actual status response
                status_response = await websocket.recv()
                status_data = json.loads(status_response)
                if status_data.get("type") == "processorStatus":
                    return {
                        "status": "connected",
                        "processor": status_data["data"]
                    }

            return {
                "status": "connected",
                "processor": None,
                "message": "Could not retrieve processor status"
            }

    except websockets.exceptions.ConnectionRefusedError:
        return {
            "status": "disconnected",
            "processor": None,
            "message": "Processing server is not running"
        }
    except Exception as e:
        return {
            "status": "error",
            "processor": None,
            "message": f"Error connecting to processing server: {str(e)}"
        }


#===================Algorithmic Uplead Functions===================


def parse_date(date_str: str) -> str:
    """
    Converts common date formats to MM-DD-YYYY or blank if not parseable.
    Logs all attempts and failures.
    """
    if not date_str:
        return ""

    # Normalize Unicode and whitespace
    original = date_str
    date_str = unicodedata.normalize('NFKC', date_str)
    date_str = (
        date_str.replace('\u202f', ' ')
                .replace('\xa0', ' ')
                .replace('\u200e', '')
                .replace('\u200b', '')
                .strip()
    )
    date_str = re.sub(r'\s+', ' ', date_str)

    formats = [
        "%B %d, %Y, %I:%M:%S %p %Z",   # May 28, 2025, 5:38:10 PM EDT
        "%b %d, %Y, %I:%M:%S %p %Z",   # Apr 26, 2025, 8:05:42 AM EDT
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S UTC",
        "%Y-%m-%d %H:%M:%S",
        "%m/%d/%y",
        "%m/%d/%Y",
        "%d-%b-%Y",
        "%Y/%m/%d %H:%M:%S %Z",        # 2025/07/02 23:03:08 JST (non-English Takeout HTML)
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S %z",        # 2024-03-01 20:39:33 +0000 (TikTok)
    ]
    # No logging inside this loop: it runs once per row of a platform
    # export (a YouTube history is routinely 10k-100k rows) and used to
    # print every failed format for every row, which alone made a real
    # upload take minutes and flooded the app-server log.
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).strftime("%m-%d-%Y")
        except ValueError:
            continue

    # Fallback to dateutil, which also copes with locale-specific shapes.
    # Timezone abbreviations it does not know ("EDT", "JST") only cost a
    # warning today but are slated to raise, so retry without a trailing
    # one — the day is all we keep, and no offset is ever applied, so the
    # abbreviation cannot change the answer.
    try:
        from dateutil.parser import parse as dateparse
    except ImportError:
        return ""
    import warnings

    for candidate in (
        date_str,
        re.sub(_TRAILING_TZ, "", date_str),
        _normalize_localized_date(date_str),
    ):
        if not candidate:
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                return dateparse(candidate).strftime("%m-%d-%Y")
        except Exception:
            continue
    logger.debug(f"parse_date: could not parse {original!r}")
    return ""


# A trailing timezone token: "EDT", "JST", "MESZ", "UTC+2", "GMT-05:00".
_TRAILING_TZ = r"\s+(?:[A-Z]{2,5}|(?:UTC|GMT)[+-]\d{1,2}(?::?\d{2})?)$"

# Month names as Google Takeout writes them in the HTML export for accounts
# in French, Spanish, German, Italian, Portuguese and Dutch, mapped to the
# English name dateutil understands. Abbreviations that coincide with
# English ("mar", "nov") are omitted — dateutil already reads those.
_LOCALIZED_MONTHS = {
    # fr
    "janv": "January", "janvier": "January", "févr": "February", "fevr": "February",
    "février": "February", "fevrier": "February", "mars": "March", "avr": "April",
    "avril": "April", "mai": "May", "juin": "June", "juil": "July", "juillet": "July",
    "août": "August", "aout": "August", "septembre": "September", "octobre": "October",
    "novembre": "November", "déc": "December", "décembre": "December", "decembre": "December",
    # es
    "ene": "January", "enero": "January", "febrero": "February", "marzo": "March",
    "abr": "April", "abril": "April", "mayo": "May", "junio": "June", "julio": "July",
    "ago": "August", "agosto": "August", "septiembre": "September", "octubre": "October",
    "noviembre": "November", "dic": "December", "diciembre": "December",
    # de
    "januar": "January", "februar": "February", "märz": "March", "marz": "March",
    "mrz": "March", "juni": "June", "juli": "July", "okt": "October", "oktober": "October",
    "dez": "December", "dezember": "December",
    # it
    "gen": "January", "gennaio": "January", "febbraio": "February", "mag": "May",
    "maggio": "May", "giu": "June", "giugno": "June", "lug": "July", "luglio": "July",
    "set": "September", "settembre": "September", "ott": "October", "ottobre": "October",
    "dicembre": "December",
    # pt
    "fev": "February", "fevereiro": "February", "março": "March", "marco": "March",
    "maio": "May", "junho": "June", "julho": "July", "setembro": "September",
    "out": "October", "outubro": "October", "novembro": "November", "dezembro": "December",
    # nl
    "mrt": "March", "maart": "March", "mei": "May",
}


def _normalize_localized_date(s: str) -> str:
    """Rewrite a non-English Takeout date into something dateutil reads.

    Only the day matters downstream, so this is deliberately lossy: the
    AM/PM word in Korean, connector words ("3 de junio de 2025"), the
    German day dot ("28. Mai") and the timezone token are all dropped.
    Applied only after the English shapes have failed, and it leaves an
    English string untouched.
    """
    s = re.sub(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日", r"\1-\2-\3", s)      # 2025年7月2日
    s = re.sub(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.", r"\1-\2-\3", s)     # 2025. 7. 2. (ko)
    s = re.sub(
        r"[^\W\d_]+\.?",
        lambda m: _LOCALIZED_MONTHS.get(m.group(0).lower().rstrip("."), m.group(0)),
        s,
    )
    s = re.sub(r"\b(?:de|del|di|van)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[^\x00-\x7F]+", " ", s)                                       # 오후 etc.
    s = re.sub(r"(\d{1,2})\.\s+(?=[A-Za-z])", r"\1 ", s)                       # 28. May
    s = re.sub(_TRAILING_TZ, "", s)
    return re.sub(r"\s+", " ", s).strip()


def looks_like_date(s):
    s = s.strip()
    # Only match if it starts with a month (abbrev or full), day, comma, year
    return bool(re.match(
        r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}", s
    ))



# Google Takeout writes the activity verb into the JSON title in the
# account's language ("Watched Foo", "Foo を視聴しました"). The verb is not
# part of the video title and would otherwise be embedded with every row.
# Add a locale here when a new export shape turns up; the HTML export keeps
# the verb outside the <a> so it never needs this.
_YOUTUBE_TITLE_PREFIXES = (
    "Watched ",              # en
    "Vous avez regardé ",    # fr
    "Has visto ",            # es
    "Assistiu a ",           # pt
    "Hai guardato ",         # it
)
_YOUTUBE_TITLE_SUFFIXES = (
    " を視聴しました", "を視聴しました",   # ja
    " angesehen",                          # de
)

# Takeout marks an ad impression "From Google Ads": in JSON under
# details[].name, in HTML in the entry's caption cell ("Details:").
_YOUTUBE_AD_MARKER = "From Google Ads"


def _clean_youtube_title(title: str) -> str:
    title = (title or "").strip()
    for prefix in _YOUTUBE_TITLE_PREFIXES:
        if title.startswith(prefix):
            title = title[len(prefix):]
            break
    for suffix in _YOUTUBE_TITLE_SUFFIXES:
        if title.endswith(suffix):
            title = title[: -len(suffix)]
            break
    return title.strip()


def _is_youtube_ad(item: dict) -> bool:
    """Takeout marks ad impressions with ``details: [{"name": "From Google Ads"}]``."""
    for detail in item.get("details") or []:
        if isinstance(detail, dict) and _YOUTUBE_AD_MARKER in str(detail.get("name", "")):
            return True
    return False


def _youtube_html_entries(soup):
    """Yield ``(body_cell, caption_text)`` per activity entry of a Takeout
    HTML export. Each entry is an ``outer-cell`` holding a body
    content-cell (the "Watched <a>…" line) and a caption content-cell
    ("Products:", "Details:", "Why is this here?"); the ad marker lives in
    the caption, so the two must be read together. Exports without the
    ``outer-cell`` wrapper fall back to a flat scan with no caption."""
    groups = soup.find_all("div", class_="outer-cell")
    if not groups:
        for cell in soup.find_all("div", class_="content-cell"):
            yield cell, ""
        return
    for group in groups:
        body = None
        caption = []
        for cell in group.find_all("div", class_="content-cell"):
            if "mdl-typography--caption" in (cell.get("class") or []):
                caption.append(cell.get_text(" ", strip=True))
            elif body is None and cell.find("a", href=True):
                body = cell
        if body is not None:
            yield body, " ".join(caption)


def parse_youtube_html(file: UploadFile):
    file.file.seek(0)
    soup = BeautifulSoup(file.file.read(), "html.parser")
    results = []
    for cell, caption in _youtube_html_entries(soup):
        a = cell.find("a", href=True)
        if a and "youtube.com/watch" in a["href"]:
            # Same rule as the JSON export: an ad impression is not a
            # choice the person made, so it does not belong on the map.
            if _YOUTUBE_AD_MARKER in caption or _YOUTUBE_AD_MARKER in cell.get_text(" ", strip=True):
                continue
            title = a.get_text(strip=True)
            link = a["href"]
            strings = list(cell.stripped_strings)
            # Print all candidate strings
            # print(f"\nparse_youtube_html: {title}\nAll strings: {strings}")
            # Try to find a string that looks like a date
            date_str = ""
            for s in strings:
                # print(f"parse_youtube_html: Candidate: {repr(s)}")
                if looks_like_date(s):
                    date_str = s
                    # print(f"parse_youtube_html: PICKED: {repr(date_str)}")
                    break
            if not date_str and strings:
                date_str = strings[-1]
                # print(f"parse_youtube_html: FALLBACK PICKED: {repr(date_str)}")
            date = parse_date(date_str)
            results.append({
                "title": title,
                "description": "",
                "date": date,
                "link": link,
                "img_url": "",
                "platform": "YouTube"
            })
    return results


def parse_youtube_json(file: UploadFile):
    file.file.seek(0)
    content = file.file.read()
    data = json.loads(content)
    results = []
    for item in data:
        if not isinstance(item, dict):
            continue
        link = item.get("titleUrl", "")
        # A removed video has no titleUrl ("Watched a video that has been
        # removed") and an ad is not something the person chose to watch —
        # neither can be enriched or linked, so neither belongs on the map.
        if not link or _is_youtube_ad(item):
            continue
        title = _clean_youtube_title(item.get("title", ""))
        date = parse_date(item.get("time", ""))
        results.append({
            "title": title,
            "description": "",
            "date": date,
            "link": link,
            "img_url": "",
            "platform": "YouTube"
        })
    return results

def _read_text(file: UploadFile) -> str:
    """Decode an uploaded text export. ``utf-8-sig`` drops the BOM Netflix
    (and Excel-resaved files) put first — without this the CSV header reads
    ``\ufeffTitle`` and every title comes back empty."""
    file.file.seek(0)
    return file.file.read().decode("utf-8-sig", errors="replace")


def parse_tiktok_txt(file: UploadFile):
    content = _read_text(file)
    lines = content.splitlines()
    entries = []
    current = {}
    for line in lines:
        if line.startswith("Date:"):
            current["date"] = parse_date(line.replace("Date:", "").strip())
        elif line.startswith("Link:"):
            current["link"] = line.replace("Link:", "").strip()
            # When link appears, we assume a full entry is ready
            entries.append({
                "title": "",
                "description": "",
                "date": current.get("date", ""),
                "link": current.get("link", ""),
                "img_url": "",
                "platform": "TikTok"
            })
            current = {}
    return entries

def parse_tiktok_json(file: UploadFile):
    file.file.seek(0)
    content = file.file.read()
    data = json.loads(content)
    results = []
    # Watch History path in JSON
    try:
        video_list = data["Your Activity"]["Watch History"]["VideoList"]
        for item in video_list:
            results.append({
                "title": "",
                "description": "",
                "date": parse_date(item.get("Date", "")),
                "link": item.get("Link", ""),
                "img_url": "",
                "platform": "TikTok"
            })
    except Exception:
        pass
    return results

def parse_netflix_csv(file: UploadFile):
    content = io.StringIO(_read_text(file))
    reader = csv.DictReader(content)
    results = []
    for row in reader:
        title = (row.get("Title") or "").strip()
        if not title:
            continue
        # Two Netflix exports exist: the per-profile "Viewing activity"
        # download (Title, Date) and the account-wide GDPR
        # ViewingActivity.csv (Profile Name, Start Time, Duration, ..., Title).
        date = parse_date(row.get("Date") or row.get("Start Time") or "")
        results.append({
            "title": title,
            "description": "",
            "date": date,
            "link": "",
            "img_url": "",
            "platform": "Netflix"
        })
    return results

def parse_netflix_numbers(file: UploadFile):
    # Save file to a temporary location because numbers-parser expects a path
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".numbers") as tmp:
        tmp.write(file.file.read())
        tmp.flush()
        from numbers_parser import Document
        doc = Document(tmp.name)
        sheet = doc.sheets[0]
        table = sheet.tables[0]
        results = []
        rows = table.rows()
        header = [c.value for c in rows[0]]  # get header row (first row)
        for row in rows[1:]:  # skip header row
            row_data = [c.value for c in row]
            # Map fields: try to get Title and Date
            row_dict = dict(zip(header, row_data))
            title = row_dict.get("Title", "")
            date = parse_date(str(row_dict.get("Date", "")))
            results.append({
                "title": title,
                "description": "",
                "date": date,
                "link": "",
                "img_url": "",
                "platform": "Netflix"
            })
        return results

def _sort_and_limit(data, max_count=None):
    """Sort by date descending (most recent first), optionally evenly sample max_count items."""
    def sort_key(row):
        try:
            return datetime.strptime(row["date"], "%m-%d-%Y")
        except Exception:
            return datetime.min

    sorted_data = sorted(data, key=sort_key, reverse=True)

    if max_count is None or max_count <= 0 or max_count >= len(sorted_data):
        return sorted_data

    # Evenly sample up to max_count items
    step = len(sorted_data) // max_count
    sampled = [sorted_data[i] for i in range(0, len(sorted_data), step)]

    return sampled[:max_count]

@app.post(
    "/merge_social_media_files_to_sparse_csv",
    dependencies=[Depends(require_upload_method(UPLOAD_MIRROR))],
)
async def merge_social_media_files_to_sparse_csv(
    slug: str = Form(...),
    youtube: Optional[UploadFile] = File(None),
    tiktok: Optional[UploadFile] = File(None),
    netflix: Optional[UploadFile] = File(None),
    max_tiktok_upload: Optional[int] = Form(2000), # <=========================================== SET MAX ROWS PER DATASET IN AN ALGORITHMIC MIRROR DATASET HERE
    max_youtube_upload: Optional[int] = Form(None),
    max_netflix_upload: Optional[int] = Form(None),
    current_user = Depends(get_current_user),
    session = Depends(get_database),
):
    if not current_user:
        # upload_sheet() re-checks this, but parsing a 300 MB export first
        # and only then answering 401 wastes the round trip.
        raise HTTPException(status_code=401, detail="Authentication required to upload datasets")

    if not (youtube or tiktok or netflix):
        raise HTTPException(status_code=422, detail="Add at least one platform export.")

    merged = []
    empty_platforms = []
    for platform, upload, parsers, limit in (
        ("YouTube", youtube, {".html": parse_youtube_html, ".json": parse_youtube_json}, max_youtube_upload),
        ("TikTok", tiktok, {".txt": parse_tiktok_txt, ".json": parse_tiktok_json}, max_tiktok_upload),
        ("Netflix", netflix, {".csv": parse_netflix_csv, ".numbers": parse_netflix_numbers}, max_netflix_upload),
    ):
        if not upload:
            continue
        if limit is not None and limit < 1:
            raise HTTPException(
                status_code=422,
                detail=f"max_{platform.lower()}_upload must be a positive integer (got {limit}).",
            )
        suffix = Path(upload.filename or "").suffix.lower()
        parser = parsers.get(suffix)
        if parser is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unsupported {platform} file type {suffix or '(none)'!r}; "
                    f"expected one of {', '.join(sorted(parsers))}."
                ),
            )
        try:
            rows = parser(upload)
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"merge_social_media[{slug}]: {platform} export failed to parse")
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Could not read the {platform} export {upload.filename!r} "
                    f"({type(e).__name__}: {e}). Is it the unmodified file the platform sent?"
                ),
            )
        if not rows:
            empty_platforms.append(platform)
        merged += _sort_and_limit(rows, limit)

    if not merged:
        raise HTTPException(
            status_code=422,
            detail=(
                "No watch history found in "
                + ", ".join(empty_platforms)
                + ". Check that each file is the platform's own export "
                "(YouTube watch-history.json/.html, TikTok user_data.json or "
                "Watch History.txt, Netflix ViewingActivity.csv)."
            ),
        )
    if empty_platforms:
        logger.warning(
            f"merge_social_media[{slug}]: no rows parsed from {', '.join(empty_platforms)}"
        )

    # Remap as before
    remapped = []
    for idx, row in enumerate(merged, 1):
        remapped.append({
            "title": row.get("title", ""),
            "text": row.get("description", ""),
            "date": row.get("date", ""),
            "group": row.get("platform", ""),
            "image": row.get("img_url", ""),
            "link": row.get("link", ""),
        })

    # Write new CSV string with updated headers/order
    output = io.StringIO()
    new_fieldnames = ["title", "text", "date", "group", "image", "link"]
    writer = csv.DictWriter(output, fieldnames=new_fieldnames)
    writer.writeheader()
    for row in remapped:
        writer.writerow(row)
    csv_string = output.getvalue()

    # (The merged CSV is persisted to object storage by upload_sheet() as
    # data/<slug>/converted_data.csv — there is no second copy on local disk.
    # An earlier debugging dump into /tmp grew by one full export per upload
    # and was never cleaned up.)

    # Optionally provide a mapping from your input CSV columns to canonical fields
    field_map = {f: f for f in new_fieldnames}

    body = CSVUploadBody(
        name="Algorithmic Mirror: " + slug,
        slug=slug,
        description='video',
        public=False,
        topics=[],
        csv_string=csv_string,
        field_map=field_map,
    )

    # Directly call upload_sheet as a function, pass current_user/session dependencies
    return upload_sheet(
        body=body,
        current_user=current_user,
        session=session,
        notes="algorithmic_mirror_dataset"
    )

@app.get("/dataset/{dataset_slug}/atlas")
def get_dataset_atlas_data(
    dataset_slug: str,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Get atlas data for a dataset - returns atlas URLs and metadata"""
    try:
        # Get and verify dataset exists
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # Check access permissions
        if not dataset.public:
            if not current_user or str(current_user.id) != dataset.owner_id:
                raise HTTPException(status_code=403, detail="Access denied to private dataset")

        # v2 datasets build their tiles AFTER the row is complete (the job is
        # not a finalize dependency), so the atlas may be about to appear or
        # be repacked; the client keeps polling while this is true
        # (Visualization/hooks/useAtlas.ts). Legacy tiles are built in the
        # pipeline before completion and never pend.
        import serving_v2

        pending = (
            serving_v2.thumbnails_pending(session, dataset.id)
            if serving_v2.is_v2_dataset(dataset)
            else False
        )
        empty = {"atlases": [], "metadata": {}, "pending": pending, "tiles": 0}

        # Try to get atlas metadata
        metadata_key = get_atlas_metadata_key(dataset_slug)

        try:
            metadata_file = get_file(metadata_key)
            if not metadata_file:
                return empty

            metadata = json.loads(metadata_file.decode('utf-8'))

            # Determine atlas dimensions ONCE from atlas_0 and apply to all.
            # Previously this loop downloaded every atlas PNG just to read
            # its dimensions — for a 7k-item dataset with 256-tile atlases
            # that's ~28 atlases × ~10 MB each = ~300 MB of network I/O
            # per atlas-list request, slow enough to trigger
            # ERR_CONTENT_LENGTH_MISMATCH at the proxy. All atlases in a
            # dataset share the same `calculate_atlas_size` result
            # (currently a constant 4096×4096), so one decode is enough.
            shared_w, shared_h = 4096, 4096
            try:
                first_key = get_atlas_key(dataset_slug, 0)
                if file_exists(first_key):
                    first_data = get_file(first_key)
                    if first_data:
                        from PIL import Image
                        import io
                        with Image.open(io.BytesIO(first_data)) as _img:
                            shared_w, shared_h = _img.size
                        logger.debug(
                            f"Atlas size {shared_w}x{shared_h} (from atlas_0)"
                        )
            except Exception as e:
                logger.warning(
                    f"Could not determine atlas dimensions for {dataset_slug}; "
                    f"falling back to 4096x4096: {e}"
                )

            # Check for atlas files directly (atlas_0.png, atlas_1.png, etc.)
            atlases = []
            atlas_index = 0
            while True:
                atlas_key = get_atlas_key(dataset_slug, atlas_index)

                if file_exists(atlas_key):
                    # Generate app server URL instead of direct storage URL.
                    # deck.gl fetches it without credentials, so a private
                    # dataset's URL carries a capability (see
                    # _require_thumbnail_access).
                    atlas_filename = f"atlas_{atlas_index}.png"
                    atlas_url = _signed_thumbnail_url(
                        dataset, f"/dataset/{dataset_slug}/atlas/{atlas_filename}"
                    )

                    atlases.append({
                        "url": atlas_url,
                        "width": shared_w,
                        "height": shared_h,
                        "index": atlas_index
                    })
                    atlas_index += 1
                else:
                    # No more atlas files found
                    break

            logger.info(f"Found {len(atlases)} atlas files for dataset {dataset_slug}")

            return {
                "atlases": atlases,
                "metadata": metadata,
                "pending": pending,
                # Tiles across every atlas (the 1x1 "default" entry excluded).
                "tiles": sum(
                    1
                    for entries in metadata.values()
                    if isinstance(entries, dict)
                    for key in entries
                    if key != "default"
                ),
            }

        except Exception as e:
            logger.error(f"Error loading atlas metadata for {dataset_slug}: {e}")
            return empty

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in get_dataset_atlas_data for {dataset_slug}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@app.get("/dataset/{dataset_slug}/atlas/{atlas_filename}")
def serve_atlas_image(
    dataset_slug: str,
    atlas_filename: str,
    request: Request,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Serve atlas images through the app server"""
    try:
        # Verify dataset exists
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # Tiles are renderings of the dataset's content: the same read gate
        # as the rest of the dataset, or the capability GET /atlas put on
        # the URL (deck.gl loads it without the session cookie).
        _require_thumbnail_access(dataset, current_user, request)

        # Validate filename (security check)
        if not atlas_filename.endswith('.png') or '..' in atlas_filename or '/' in atlas_filename:
            raise HTTPException(status_code=400, detail="Invalid filename")

        # Generate storage key
        atlas_key = f"thumbnails/{dataset_slug}/{atlas_filename}"

        # Get file from storage
        file_data = get_file(atlas_key)
        if not file_data:
            raise HTTPException(status_code=404, detail="Atlas image not found")

        # Return image with proper headers including CORS
        return Response(
            content=file_data,
            media_type="image/png",
            headers={
                "Cache-Control": "no-cache",  # Always revalidate — atlas changes on incremental updates
                "Content-Disposition": f"inline; filename={atlas_filename}",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET",
                "Access-Control-Allow-Headers": "*"
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving atlas image {atlas_filename} for dataset {dataset_slug}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@app.get("/dataset/{dataset_slug}/thumbnail/{thumbnail_filename}")
def serve_thumbnail_image(
    dataset_slug: str,
    thumbnail_filename: str,
    request: Request,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Serve individual thumbnail images through the app server"""
    try:
        # Verify dataset exists
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        # A thumbnail is a rendering of one item of the dataset: public
        # datasets serve to anyone, private ones to a reader (the selection
        # panel's <img> carries the session cookie) or a signed URL.
        _require_thumbnail_access(dataset, current_user, request)

        # Validate filename (security check)
        if not thumbnail_filename.endswith('.png') or '..' in thumbnail_filename or '/' in thumbnail_filename:
            raise HTTPException(status_code=400, detail="Invalid filename")

        # Generate storage key
        thumbnail_key = f"thumbnails/{dataset_slug}/{thumbnail_filename}"

        # Get file from storage
        file_data = get_file(thumbnail_key)
        if not file_data:
            raise HTTPException(status_code=404, detail="Thumbnail not found")

        # Return image with proper headers including CORS
        return Response(
            content=file_data,
            media_type="image/png",
            headers={
                "Cache-Control": "public, max-age=3600",  # Cache for 1 hour
                "Content-Disposition": f"inline; filename={thumbnail_filename}",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET",
                "Access-Control-Allow-Headers": "*"
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving thumbnail {thumbnail_filename} for dataset {dataset_slug}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


# ── Stored content files (ADR-083) ──
#
# A folder upload's files live in the deployment's bucket under
# data/<slug>/content/<filename>, and nothing in the bucket is readable by
# plain URL any more: an object's link is the path GET /dataset/{slug}/files/
# {filename} below, served under the same access rules as the dataset's
# tiles — a reader's session or API key, or the signed capability the gated
# /atlas route hands out, so a private dataset's files open from the same
# browser that opened its map and from nowhere else.
#
# The files are user uploads served from the app server's own origin (the
# site's origin behind the proxy), so only types a browser renders without
# running anything are shown inline; HTML, SVG, XML and everything unknown
# come down as attachments, and ``nosniff`` keeps text/plain text.
INLINE_CONTENT_TYPES = frozenset({
    "application/pdf",
    "text/plain", "text/csv", "text/markdown",
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
    "image/tiff", "image/avif",
})
INLINE_CONTENT_PREFIXES = ("audio/", "video/")


def _content_disposition(filename: str, content_type: str) -> str:
    inline = content_type in INLINE_CONTENT_TYPES or content_type.startswith(INLINE_CONTENT_PREFIXES)
    kind = "inline" if inline else "attachment"
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def _stored_content_response(dataset, filename: str) -> Response:
    """The bytes of ``data/<slug>/content/<filename>`` as a response typed
    from the name; 404 when the dataset has no such file. The caller has
    checked the dataset's access rules."""
    if (
        not filename or filename in (".", "..") or "/" in filename
        or "\\" in filename or any(ch in filename for ch in "\x00\r\n")
    ):
        raise HTTPException(status_code=404, detail="File not found")
    file_data = get_file(content_storage_key(dataset.slug, filename))
    if not file_data:
        raise HTTPException(status_code=404, detail="File not found")
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    visibility = "public" if dataset.public else "private"
    return Response(
        content=file_data,
        media_type=content_type,
        headers={
            "Cache-Control": f"{visibility}, max-age=3600",
            "Content-Disposition": _content_disposition(filename, content_type),
            "X-Content-Type-Options": "nosniff",
        },
    )


def _own_content_file(dataset, link) -> Optional[str]:
    """The stored filename ``link`` names when it is one of THIS dataset's
    content files — the API path the ingest writes, or the legacy URL into
    the bucket — else None. A link naming another dataset's prefix is data,
    not a file this dataset may serve."""
    parsed = parse_content_link(link)
    if parsed is None or parsed[0] != dataset.slug:
        return None
    return parsed[1]


@app.get("/dataset/{dataset_slug}/files/{filename}")
def serve_dataset_file(
    dataset_slug: str,
    filename: str,
    request: Request,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """An uploaded file of a folder dataset, under the dataset's access rules."""
    try:
        dataset = DatasetTable().get_record_by_slug(session, dataset_slug)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        # Public datasets serve to anyone; private ones to a reader (the
        # selection panel's link and the overlay's <iframe> carry the session
        # cookie) or to the signed capability, exactly like the tiles.
        _require_thumbnail_access(dataset, current_user, request)
        return _stored_content_response(dataset, filename)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving file {filename!r} for dataset {dataset_slug}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _serve_local_file_link(link: str, dataset):
    """FileResponse for a ``file://`` item link — only when ``dataset`` is a
    local file source (legacy live folder; v2 folder / git / gdrive) AND the
    link resolves inside that dataset's own tree. Anything else is a 404:
    a ``file://`` value in a CSV cell or a push payload is data, not a path
    this server opens."""
    root = _dataset_local_tree(dataset)
    if root is None or not link or not link.startswith("file://"):
        raise HTTPException(status_code=404, detail="No local file available")
    requested = os.path.realpath(_container_path(link[len("file://"):]))
    try:
        contained = os.path.commonpath([root, requested]) == root
    except ValueError:
        contained = False
    if not contained or not os.path.isfile(requested):
        raise HTTPException(status_code=404, detail="File not found")
    content_type, _ = mimetypes.guess_type(requested)
    return FileResponse(
        requested,
        media_type=content_type or "application/octet-stream",
        filename=os.path.basename(requested),
    )


@app.get("/dataset/{dataset_id}/content/{object_id}")
def serve_object_content(
    dataset_id: int,
    object_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    """Serve the original content file for an object (PDF, image, etc.)."""
    try:
        dataset_table = DatasetTable()
        dataset = dataset_table.get_record_by_id(session, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        if not dataset.public:
            if not current_user or str(current_user.id) != dataset.owner_id:
                raise HTTPException(status_code=403, detail="Access denied")

        import serving_v2

        if serving_v2.is_v2_dataset(dataset):
            # v2 items carry their source link: a URL (redirect) or, for a
            # locally watched folder, a file:// path (served from disk).
            link = serving_v2.get_item_link(session, dataset_id, object_id)
            if not link:
                raise HTTPException(status_code=404, detail="Object not found")
            if link.startswith("file://"):
                return _serve_local_file_link(link, dataset)
            own_file = _own_content_file(dataset, link)
            if own_file is not None:
                return _stored_content_response(dataset, own_file)
            if is_legacy_store_link(link):
                # A URL into the (private) bucket for some OTHER dataset's
                # file: nothing this dataset may serve, and a redirect to
                # the bucket could only 403.
                raise HTTPException(status_code=404, detail="No content file available for this item")
            if urlparse(link).scheme in ("http", "https"):
                from starlette.responses import RedirectResponse

                return RedirectResponse(url=link)
            raise HTTPException(status_code=404, detail="No content file available for this item")

        object_table = ObjectTable()
        obj = object_table.get_object_by_id_short(session, object_id)
        if not obj or obj.dataset_id != dataset_id:
            raise HTTPException(status_code=404, detail="Object not found")

        # For live folder datasets, serve the local file directly — from
        # inside the dataset's own tree only. A file:// link on any other
        # kind of dataset is data, not a path: it falls through to the
        # storage lookup below exactly as before.
        if obj.link and obj.link.startswith("file://") and _dataset_local_tree(dataset) is not None:
            return _serve_local_file_link(obj.link, dataset)

        # Storage-backed (folder) datasets: the link names one of the
        # dataset's own stored files — the API path the ingest writes, or
        # the URL into the bucket that rows ingested before ADR-083 carry —
        # and the bytes come from storage here. The bucket is private, so a
        # redirect to it would only ever 403; only a genuinely external
        # http(s) link is redirected.
        own_file = _own_content_file(dataset, obj.link) if obj.link else None
        if own_file is not None:
            return _stored_content_response(dataset, own_file)

        candidates = []
        if obj.link:
            if is_legacy_store_link(obj.link):
                # A URL into the (private) bucket for some OTHER dataset's
                # file is data, not a file this dataset may serve — and a
                # redirect to the bucket could only 403.
                raise HTTPException(status_code=404, detail="Content file not found")
            parsed = urlparse(obj.link)
            if parsed.scheme in ('http', 'https'):
                from starlette.responses import RedirectResponse

                return RedirectResponse(url=obj.link)
            if not parsed.scheme:
                # A bare storage key or filename: only under THIS dataset's
                # own content prefix (the link is dataset data, and the
                # bucket holds every dataset's files).
                prefix = content_storage_key(dataset.slug, "")
                if obj.link.startswith(prefix):
                    candidates.append(obj.link[len(prefix):])
                elif "/" not in obj.link:
                    candidates.append(obj.link)

        # The file may be stored under the object's title.
        for ext in ['', '.pdf', '.png', '.jpg', '.jpeg']:
            candidates.append(f"{obj.title}{ext}")

        for name in candidates:
            if not name or "/" in name or name in (".", ".."):
                continue
            if get_file(content_storage_key(dataset.slug, name)):
                return _stored_content_response(dataset, name)

        raise HTTPException(status_code=404, detail="Content file not found")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving content for object {object_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@app.get("/topic/{topic_id}")
def get_topic_data_endpoint(
    topic_id: int,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    # A topic's member ids are a view of its dataset: resolve the dataset
    # first and apply the same read gate (404 for an unknown topic).
    dataset_id = _topic_dataset_id(session, topic_id)
    if dataset_id is None:
        raise HTTPException(status_code=404, detail="Topic not found")
    require_dataset_read_access(
        DatasetTable().get_record_by_id(session, dataset_id), current_user
    )
    return get_topic_data(topic_id, session)


# ── System Settings endpoints ──


def _mask_key(key: str) -> str:
    """Mask an API key to show only the last 4 characters."""
    if not key or len(key) <= 4:
        return "****"
    return "..." + key[-4:]


@app.get("/system-settings")
def get_system_settings_endpoint(
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    # Deployment-wide configuration (masked provider keys, endpoint URLs,
    # which keys are set): the AI Settings modal reads it in admin mode
    # only; a user's own tier is GET /v1/auth/me/settings.
    require_admin_user(current_user)
    from shared.ai_client.settings import (
        get_chat_provider, get_chat_model as _get_chat_model,
        get_embedding_provider, get_embedding_model_name,
        get_api_key_for_provider,
        get_include_images, get_image_embedding_method, get_image_item_policy,
        get_vlm_model,
        get_context_enriched_captions, get_clustering_methods,
        get_topic_methods, get_kmeans_k, provider_model_warnings,
    )

    # Return the *effective* config (DB overrides merged with env var defaults)
    from shared.ai_client.settings import get_system_settings as _get_ss
    _ss = _get_ss()
    result = {
        "chat_provider": get_chat_provider(),
        "chat_model": _get_chat_model(),
        "embedding_provider": get_embedding_provider(),
        "embedding_model": get_embedding_model_name(),
        # Legacy fields (kept for backward compat)
        "topic_mode": _ss.get("topic_mode") or os.getenv("TOPIC_MODE", "top_down"),
        "clustering_method": _ss.get("clustering_method") or os.getenv("CLUSTERING_METHOD", "hdbscan"),
        # New pipeline settings
        "include_images": get_include_images(),
        "image_embedding_method": get_image_embedding_method(),
        "image_item_policy": get_image_item_policy(),
        "vlm_model": get_vlm_model(),
        "context_enriched_captions": get_context_enriched_captions(),
        "clustering_methods": get_clustering_methods(),
        "topic_methods": get_topic_methods(),
        "kmeans_k": get_kmeans_k(),
        "hdbscan_min_cluster_size_pct": _ss.get("hdbscan_min_cluster_size_pct", 5),
        "hdbscan_min_samples": _ss.get("hdbscan_min_samples", 5),
        "cluster_selection_method": _ss.get("cluster_selection_method", "eom"),
        "topdown_sample_size": _ss.get("topdown_sample_size", 10),
        "topdown_hierarchy_depth": _ss.get("topdown_hierarchy_depth", "auto"),
        "topdown_min_subcluster_size": _ss.get("topdown_min_subcluster_size", 20),
        # ADR-064: frontmatter-based article dating (default "auto"; "off" = mtime).
        "date_frontmatter_key": _ss.get("date_frontmatter_key", "auto"),
        # Latent manipulation / concept seeding
        "concept_seeding_enabled": _ss.get("concept_seeding_enabled", False),
        "concept_seeding_count": _ss.get("concept_seeding_count", 3),
        "concept_k_values": _ss.get("concept_k_values", [-1, 0, 2, 5]),
        "concept_exemplar_count": _ss.get("concept_exemplar_count", 30),
        # ADR-078: the engine NEW datasets are created on (doors at parity
        # only; see shared/engine_routing.py). AI Settings → env → legacy.
        "default_engine": get_default_engine(_ss),
    }

    # Include masked API keys for any hosted providers
    for provider, key_field in [
        ("openai", "openai_api_key"),
        ("anthropic", "anthropic_api_key"),
        ("azure-openai", "azure_openai_api_key"),
        ("cohere", "cohere_api_key"),
        ("huggingface", "huggingface_api_token"),
    ]:
        key = get_api_key_for_provider(provider)
        result[key_field] = _mask_key(key) if key else ""

    # Include Azure-specific config (non-secret, no masking needed)
    result["azure_openai_base_url"] = _ss.get("azure_openai_base_url") or os.getenv("AZURE_OPENAI_BASE_URL", "")
    result["azure_openai_api_version"] = _ss.get("azure_openai_api_version") or os.getenv("AZURE_OPENAI_API_VERSION", "")

    # HuggingFace-specific config (non-secret endpoint URL)
    result["huggingface_endpoint_url"] = _ss.get("huggingface_endpoint_url") or os.getenv("HUGGINGFACE_ENDPOINT_URL", "")

    # Tell the frontend which fields came from DB vs env vars
    # so it can avoid writing env-var defaults back to the DB
    result["_sources"] = {
        "chat_provider": "db" if _ss.get("chat_provider") else "env",
        "chat_model": "db" if _ss.get("chat_model") else "env",
        "embedding_provider": "db" if _ss.get("embedding_provider") else "env",
        "embedding_model": "db" if _ss.get("embedding_model") else "env",
        "topic_mode": "db" if _ss.get("topic_mode") else "env",
        "clustering_method": "db" if _ss.get("clustering_method") else "env",
        "include_images": "db" if _ss.get("include_images") is not None else "env",
        "image_embedding_method": "db" if _ss.get("image_embedding_method") else "env",
        "image_item_policy": "db" if _ss.get("image_item_policy") else "env",
        "clustering_methods": "db" if _ss.get("clustering_methods") else "env",
        "topic_methods": "db" if _ss.get("topic_methods") else "env",
        "default_engine": "db" if _ss.get("default_engine") else "env",
    }

    # Surface provider/model incompatibilities (e.g. a claude-* model resolved
    # onto the openai provider) so a mismatch is visible before Q&A 404s.
    result["warnings"] = provider_model_warnings()

    return result


@app.patch("/system-settings")
def update_system_settings_endpoint(
    body: Dict[str, Any],
    session: Session = Depends(get_database),
    # ADR-056 Phase B: system-settings is the admin-managed deployment-
    # policy tier. Per-user preferences go via /v1/auth/me/settings.
    # Non-admins get 403 here. The Phase B.1 migration auto-promoted
    # all pre-existing non-tenant users to admin so existing flows
    # don't break on day one (loose-start posture); tightening is
    # opt-out via `make user demote email=...`.
    admin = Depends(require_admin(get_current_user)),
):
    ALLOWED_KEYS = {
        "chat_provider", "chat_model",
        "embedding_provider", "embedding_model",
        "openai_api_key", "anthropic_api_key",
        "azure_openai_api_key", "azure_openai_base_url", "azure_openai_api_version",
        "cohere_api_key",
        "huggingface_api_token", "huggingface_endpoint_url",
        # Legacy (kept for compat)
        "topic_mode", "clustering_method",
        # New pipeline settings
        "include_images", "image_embedding_method", "vlm_model",
        "context_enriched_captions",
        # ADR-080: how a v2 item's vector weighs an embedded image chunk
        "image_item_policy",
        "clustering_methods", "topic_methods", "kmeans_k",
        "hdbscan_min_cluster_size_pct", "hdbscan_min_samples",
        "cluster_selection_method",
        "topdown_sample_size", "topdown_hierarchy_depth",
        "topdown_min_subcluster_size",
        # v2 analysis plane (ADR-072 parity)
        "topdown_cluster_space", "projection_method",
        # ADR-064: frontmatter-based article dating
        "date_frontmatter_key",
        # Latent manipulation / concept seeding
        "concept_seeding_enabled", "concept_seeding_count",
        "concept_k_values", "concept_exemplar_count",
        # ADR-078: deployment default engine for new datasets
        "default_engine",
    }

    # Only accept known keys
    updates = {k: v for k, v in body.items() if k in ALLOWED_KEYS}

    # The default engine is an enum; refuse anything else before it is
    # stored (a typo must not read as "legacy" by accident). "" / None
    # clear the key so the environment variable applies again.
    if "default_engine" in updates and updates["default_engine"] not in ("", None):
        engine = normalize_engine(updates["default_engine"])
        if engine is None:
            return JSONResponse(
                status_code=422,
                content={
                    "detail": "default_engine must be 'legacy' or 'v2'",
                    "errors": ["default_engine must be 'legacy' or 'v2'"],
                },
            )
        updates["default_engine"] = engine

    row = session.query(SystemSettings).filter(SystemSettings.id == 1).first()
    if row is None:
        row = SystemSettings(id=1, settings={}, updated_at=datetime.utcnow())
        session.add(row)

    # Read stored settings as plaintext for the merge. ADR-057:
    # the column may hold encrypted blobs from a prior write; decrypt
    # so the merge operates on consistent values.
    from shared.auth.crypto import decrypt_secret_fields
    current = decrypt_secret_fields(row.settings or {})

    # Merge updates — skip masked API key values (they didn't change)
    for k, v in updates.items():
        if k in (
            "openai_api_key",
            "anthropic_api_key",
            "azure_openai_api_key",
            "cohere_api_key",
            "huggingface_api_token",
        ):
            if v and not v.startswith("..."):
                current[k] = v
            # If v is empty string or None, clear the key
            elif v == "" or v is None:
                current.pop(k, None)
        else:
            if v is None or v == "":
                current.pop(k, None)
            else:
                current[k] = v

    # The embedding provider and model are a PAIR: refuse to store a
    # deployment default that no dataset could embed with (a provider whose
    # model comes from another provider — e.g. Cohere pinned while
    # EMBEDDING_MODEL still names an OpenAI model). Validated over the
    # merged row about to be stored, through the resolver every door uses.
    if "embedding_provider" in updates or "embedding_model" in updates:
        from shared.ai_client.settings import EmbeddingConfigError, resolve_embedding_space

        try:
            resolve_embedding_space({}, system=current)
        except EmbeddingConfigError as exc:
            return JSONResponse(
                status_code=422,
                content={"detail": str(exc), "errors": [str(exc)]},
            )

    # ADR-057 D.2: encrypt secret-flagged fields before persisting
    # to the DB. The current dict in memory still holds plaintext
    # values for the validate_pipeline_settings call below.
    from shared.auth.crypto import encrypt_secret_fields
    row.settings = encrypt_secret_fields(current)
    row.updated_at = datetime.utcnow()

    # Validate settings before saving (operates on plaintext)
    from shared.ai_client.settings import validate_pipeline_settings
    validation_errors = validate_pipeline_settings(current)
    # Filter out warnings — only block on real errors
    blocking_errors = [e for e in validation_errors if not e.startswith("Warning:")]
    if blocking_errors:
        return JSONResponse(
            status_code=422,
            content={"detail": blocking_errors[0], "errors": blocking_errors},
        )

    # Force SQLAlchemy to detect JSON dict mutation
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(row, "settings")

    session.commit()

    # Invalidate the settings cache so changes take effect immediately
    from shared.ai_client.settings import invalidate_cache
    invalidate_cache()

    warnings = [e for e in validation_errors if e.startswith("Warning:")]
    return {"status": "ok", "warnings": warnings}


# ---------------------------------------------------------------------------
# Per-user settings (ADR-056 Phase B): /v1/auth/me/settings GET + PATCH.
#
# These endpoints let any signed-in user manage their personal
# PipelineSettings overrides — separate from /system-settings, which is
# the admin-managed deployment-default tier. Query-time AI calls still
# resolve to /system-settings only (see ADR-056 §"Query-time
# resolution"); these user-tier settings only affect upload-time.
# ---------------------------------------------------------------------------


def _redact_secrets(settings_dict: dict) -> dict:
    """Return a copy of ``settings_dict`` with secret-flagged values
    masked. The masking format matches the existing /system-settings
    convention (``"..." + last4``) so the AISettingsModal client's
    ``startsWith('...')`` placeholder check works for both endpoints
    without per-endpoint branching.
    """
    from shared.ai_client.settings_schema import secret_keys

    secret_field_names = secret_keys()
    out = dict(settings_dict)
    for k in list(out.keys()):
        v = out[k]
        if k in secret_field_names and isinstance(v, str) and v:
            out[k] = ("****" if len(v) <= 4 else "..." + v[-4:])
    return out


@app.get(
    "/v1/auth/me/settings",
    tags=["user-settings"],
    summary="Return effective + per-user pipeline settings",
    description=(
        "Returns both the user's personal `user_settings` overrides "
        "(the values they've explicitly set) AND the merged "
        "`effective_settings` they'll see at upload-time. Secret-"
        "flagged values (API keys) are truncated to prefix-only — "
        "the full credential is never returned over the wire. See "
        "ADR-056."
    ),
)
def get_my_settings(
    current_user = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    from shared.ai_client.settings import (
        get_effective_settings_for_upload,
        get_user_settings,
    )

    user_settings = get_user_settings(current_user)
    effective = get_effective_settings_for_upload(current_user)

    # Track which effective values are *inherited* from the system tier
    # so the UI can render an "inherited from defaults" indicator
    # without needing to refetch /system-settings.
    inherited = sorted(set(effective.keys()) - set(user_settings.keys()))

    return {
        "user_settings": _redact_secrets(user_settings),
        "effective_settings": _redact_secrets(effective),
        "inherited_from_system": inherited,
    }


@app.patch(
    "/v1/auth/me/settings",
    tags=["user-settings"],
    summary="Update the caller's per-user pipeline settings",
    description=(
        "Validates the body against the canonical `PipelineSettings` "
        "schema. Fields explicitly set to `null` are deleted from "
        "`user.settings` (so they fall through to system defaults). "
        "Omitted fields are left unchanged. Provided non-null values "
        "replace the current entry. See ADR-056."
    ),
)
def patch_my_settings(
    body: PipelineSettings,
    request: Request,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    # `exclude_unset=True` distinguishes "field omitted" from "field set
    # to null". Only fields the client explicitly mentioned land in the
    # delta — that's what lets us implement null-deletes-key semantics
    # without confusing absence with explicit removal.
    explicit_fields = body.model_dump(exclude_unset=True)

    # Read the stored dict (may contain encrypted blobs from a prior
    # write) into plaintext form so the merge below operates on
    # consistent shapes. ADR-057.
    from shared.auth.crypto import decrypt_secret_fields, encrypt_secret_fields
    # Coerce to a dict before merging. `users.settings` is a plain JSON
    # column, so a legacy / double-encoded row can surface as a JSON
    # *string* (or any non-dict) on read — `dict("{}")` would raise
    # ValueError and 500 the request. Mirror the robust coercion the GET
    # path already applies in get_user_settings (settings.py) so both
    # endpoints treat a non-dict as "no settings yet".
    stored = current_user.settings if isinstance(current_user.settings, dict) else {}
    current = decrypt_secret_fields(dict(stored))
    for key, value in explicit_fields.items():
        if value is None or value == "":
            # null deletes; so does a blanked string — the AI Settings modal
            # blanks embedding_model when the provider changes, and a stored
            # '' used to pin "no model" on top of the deployment default.
            current.pop(key, None)
        else:
            current[key] = value           # non-null sets

    # The embedding provider and model are a PAIR: a user tier that pins a
    # provider must resolve, with the tenant + deployment tiers beneath it,
    # to a model that provider can run — otherwise every dataset this user
    # creates on the v2 engine fails in the embed step. Same resolver as
    # every upload door.
    if "embedding_provider" in explicit_fields or "embedding_model" in explicit_fields:
        from shared.ai_client.settings import (
            EmbeddingConfigError,
            get_tenant_settings,
            resolve_embedding_space,
        )

        try:
            resolve_embedding_space(
                {**get_tenant_settings(current_user), **current},
                origin="your AI Settings",
            )
        except EmbeddingConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    # Encrypt secret-flagged fields before persisting (ADR-057 D.2).
    current_user.settings = encrypt_secret_fields(current)
    session.commit()

    # Refresh the per-user cache so the caller's next upload sees the
    # change immediately, not after a 30s TTL expiry.
    from shared.ai_client.settings import (
        invalidate_user_settings,
        get_effective_settings_for_upload,
        get_user_settings,
    )
    invalidate_user_settings(current_user.id)

    effective = get_effective_settings_for_upload(current_user)
    inherited = sorted(set(effective.keys()) - set(current.keys()))

    return {
        "user_settings": _redact_secrets(current),
        "effective_settings": _redact_secrets(effective),
        "inherited_from_system": inherited,
    }


@app.get("/embedding-models")
def get_embedding_models_endpoint():
    """Return the curated embedding model registry.

    The registry is the source of truth for which models the UI exposes in
    the AI Settings modal. Each entry declares its primary provider and
    fallback providers, so the frontend can default the provider dropdown
    based on what the user already has configured.
    """
    from shared.ai_client.embedding_registry import registry_as_json
    from shared.ai_client.settings import (
        get_api_key_for_provider,
        detect_default_provider,
    )

    # Tell the client which providers are currently configured so it can
    # grey out models whose only path requires an unconfigured provider.
    available = []
    for provider in ("openai", "azure-openai", "cohere", "huggingface", "gemini"):
        if get_api_key_for_provider(provider):
            available.append(provider)
    if os.getenv("OLLAMA_BASE_URL"):
        available.append("ollama")
    # Always include the env-auto-detected provider as a safety net.
    available.append(detect_default_provider())

    return {
        "models": registry_as_json(),
        "available_providers": sorted(set(available)),
    }


@app.get("/ollama/models")
def get_ollama_models():
    import requests as req
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
    try:
        resp = req.get(f"{ollama_url}/api/tags", timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            all_models = data.get("models", [])
            # Separate into chat and embedding models based on family/name heuristics
            EMBED_KEYWORDS = ("embed", "bge", "e5-", "gte-", "nomic-embed")
            chat_models = []
            embedding_models = []
            for m in all_models:
                name = m["name"].lower()
                if any(kw in name for kw in EMBED_KEYWORDS):
                    embedding_models.append(m["name"])
                else:
                    chat_models.append(m["name"])
            return {
                "models": [m["name"] for m in all_models],
                "chat_models": chat_models,
                "embedding_models": embedding_models,
            }
        else:
            raise HTTPException(status_code=502, detail="Ollama not reachable")
    except Exception as e:
        logger.error(f"Ollama not reachable at {ollama_url}: {e}")
        raise HTTPException(status_code=502, detail="Ollama not reachable")


@app.post("/ollama/pull")
def pull_ollama_model(
    body: Dict[str, Any],
    current_user = Depends(get_current_user),
):
    """Pull an Ollama model by name.

    Accepts any Ollama-resolvable tag, including HuggingFace GGUF references
    like ``hf.co/<user>/<repo>``. The request blocks until the pull completes
    (or fails), so clients should use a long timeout.

    Admin only: a pull writes gigabytes to the deployment's disk and
    changes which models every user can pick.
    """
    require_admin_user(current_user)
    import requests as req

    name = (body or {}).get("name")
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(status_code=400, detail="'name' is required")
    name = name.strip()

    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
    try:
        # stream=false returns a single JSON blob when the pull finishes.
        resp = req.post(
            f"{ollama_url}/api/pull",
            json={"name": name, "stream": False},
            timeout=60 * 30,
        )
    except Exception as e:
        logger.error(f"Ollama not reachable at {ollama_url}: {e}")
        raise HTTPException(status_code=502, detail="Ollama not reachable")

    if resp.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"Ollama pull failed ({resp.status_code}): {resp.text[:500]}",
        )

    data = {}
    try:
        data = resp.json()
    except Exception:
        pass
    status = data.get("status") or "success"
    return {"status": status, "name": name}


@app.get("/vlm-models/catalog")
def get_vlm_models_catalog():
    """Return the curated VLM (image captioner) catalog plus install state.

    Mirrors ``/chat-models/catalog``: tells the client which recommended
    VLMs (LLaVA variants, Llama 3.2 Vision, GPT-4o mini, …) exist and which
    Ollama tags are already pulled, so the AI Settings modal can offer a
    "Pull" button for the un-installed ones.
    """
    import requests as req
    from shared.ai_client import vlm_catalog_as_dicts

    installed: List[str] = []
    ollama_available = False
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
    try:
        resp = req.get(f"{ollama_url}/api/tags", timeout=5)
        if resp.status_code == 200:
            ollama_available = True
            installed = [m["name"] for m in resp.json().get("models", [])]
    except Exception:
        ollama_available = False

    return {
        "models": vlm_catalog_as_dicts(),
        "ollama_available": ollama_available,
        "installed_ollama_tags": installed,
    }


@app.get("/chat-models/catalog")
def get_chat_models_catalog():
    """Return the curated chat-model catalog plus installation state.

    ``installed_ollama_tags`` lists which of the recommended Ollama models
    are currently pulled on the local Ollama server. The UI uses this to
    show a "Pull" button for any recommended model that isn't installed
    yet. The field is empty (and ``ollama_available`` is False) when Ollama
    is unreachable — hosted models still show up either way.
    """
    import requests as req
    from shared.ai_client import catalog_as_dicts

    installed: List[str] = []
    ollama_available = False
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
    try:
        resp = req.get(f"{ollama_url}/api/tags", timeout=5)
        if resp.status_code == 200:
            ollama_available = True
            installed = [m["name"] for m in resp.json().get("models", [])]
    except Exception:
        ollama_available = False

    return {
        "models": catalog_as_dicts(),
        "ollama_available": ollama_available,
        "installed_ollama_tags": installed,
    }

"""Deploy-time branded-app registry (ADR-074).

LatentLab is one codebase deployed independently as one of several branded
products: the "platform" flagship (Latent Lab), "mirror" (Algorithmic
Mirror) and "filescape" (filescape, which ships only as the macOS DMG). A
deployment *is* exactly one app, chosen at process start by ``LATENTLAB_APP``.
There is no per-request or per-host brand resolution — each app has its own
database, storage and accounts.

A deployment also runs on exactly one *surface*, ``LATENTLAB_SURFACE``:
``web`` (Docker) or ``electron`` (the DMG; the Electron launcher forces this
value). The surface matters because the same app can expose different
ingest doors per surface — filescape on the web is a landing/download page
that accepts no uploads at all, while filescape in Electron accepts local
folders.

This module is the single source of truth for (app, surface) → allowed
upload methods. The app server enforces it at the HTTP boundary (see
``app_server/app_gating.py``) and publishes it at ``GET /v1/app`` so the
client renders the same tab set the server will accept. The method tokens
deliberately match the client upload-tab ``value`` strings.

The client resolves its own branding (name, theme) from the build-time
``NEXT_PUBLIC_LATENTLAB_APP``; that only drives presentation. Anything
security-relevant reads the server-side value here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from types import MappingProxyType
from typing import Dict, Mapping, Optional, Tuple

from .utils.logging import get_logger

logger = get_logger()

APP_ENV = "LATENTLAB_APP"
SURFACE_ENV = "LATENTLAB_SURFACE"
DEFAULT_APP_SLUG = "platform"
DEFAULT_SURFACE = "web"

SURFACE_WEB = "web"
SURFACE_ELECTRON = "electron"
SURFACES: Tuple[str, ...] = (SURFACE_WEB, SURFACE_ELECTRON)

# Canonical upload-method tokens. These match the client upload-tab values.
UPLOAD_SHEET = "sheet"              # CSV / Google Sheet (also /dataset/{id}/append)
UPLOAD_FOLDER = "folder"            # multipart files / server folder path
UPLOAD_LIVE_URL = "live-url"        # git / gdrive live sources
UPLOAD_LIVE_FOLDER = "live-folder"  # local-folder watching (DATASETS_PATH)
UPLOAD_MIRROR = "mirror"            # social-media exports (YouTube/TikTok/Netflix)
UPLOAD_GENERATE = "generate"        # ADR-073 agentic collection (hosted only)
UPLOAD_TENANT_PUSH = "tenant-push"  # ADR-053 partner push
UPLOAD_MAIL = "mail"                # ADR-082 Apple Mail on this Mac (filescape desktop only)

ALL_UPLOAD_METHODS: Tuple[str, ...] = (
    UPLOAD_SHEET,
    UPLOAD_FOLDER,
    UPLOAD_LIVE_URL,
    UPLOAD_LIVE_FOLDER,
    UPLOAD_MIRROR,
    UPLOAD_GENERATE,
    UPLOAD_TENANT_PUSH,
    UPLOAD_MAIL,
)


@dataclass(frozen=True)
class AppSpec:
    """Static identity + per-surface capability for one branded deployment."""

    slug: str
    name: str
    display_name: str
    tagline: str
    # 'light' | 'dark' — the brand's default; users can still toggle.
    default_theme: str
    # surface -> upload-method tokens that surface exposes. A surface absent
    # from the mapping exposes nothing.
    upload_methods: Mapping[str, Tuple[str, ...]]

    def allowed_upload_methods(self, surface: str) -> Tuple[str, ...]:
        return tuple(self.upload_methods.get(surface, ()))


def _spec(
    slug: str,
    name: str,
    display_name: str,
    tagline: str,
    default_theme: str,
    upload_methods: Dict[str, Tuple[str, ...]],
) -> AppSpec:
    return AppSpec(
        slug=slug,
        name=name,
        display_name=display_name,
        tagline=tagline,
        default_theme=default_theme,
        upload_methods=MappingProxyType(dict(upload_methods)),
    )


# The social-media export door belongs to the Algorithmic Mirror product:
# Latent Lab opens every other door and leaves that one to the Mirror
# deployment (mirror.media.mit.edu), so its tab does not appear on the
# platform's upload page.
# The Apple Mail door (ADR-082) reads the signed-in Mac user's own mail
# store, so it exists only in the filescape desktop app.
_PLATFORM_WEB = tuple(
    m for m in ALL_UPLOAD_METHODS if m not in (UPLOAD_MIRROR, UPLOAD_MAIL)
)
# Electron is single-user and ships no generate-worker (ADR-073) and no
# partner-push surface (ADR-053), so those two doors stay closed there too.
_PLATFORM_ELECTRON = (
    UPLOAD_SHEET,
    UPLOAD_FOLDER,
    UPLOAD_LIVE_URL,
    UPLOAD_LIVE_FOLDER,
)

_APPS: Dict[str, AppSpec] = {
    "platform": _spec(
        slug="platform",
        name="latentlab",
        display_name="Latent Lab",
        tagline="Explore the shape of your data.",
        default_theme="dark",
        upload_methods={
            SURFACE_WEB: _PLATFORM_WEB,
            SURFACE_ELECTRON: _PLATFORM_ELECTRON,
        },
    ),
    "mirror": _spec(
        slug="mirror",
        name="algorithmic-mirror",
        display_name="Algorithmic Mirror",
        tagline="See the reflection of your digital diet.",
        default_theme="dark",
        # Only the social-media export door. The merge endpoint builds a
        # CSV and calls upload_sheet() internally — that internal call is
        # not an HTTP door and is not gated.
        upload_methods={
            SURFACE_WEB: (UPLOAD_MIRROR,),
            SURFACE_ELECTRON: (UPLOAD_MIRROR,),
        },
    ),
    "filescape": _spec(
        slug="filescape",
        name="filescape",
        display_name="filescape",
        tagline="A living map of everything you keep.",
        default_theme="light",
        # The product is the DMG. On the web, filescape is a landing page
        # with a download button and exposes no ingest door at all.
        upload_methods={
            SURFACE_WEB: (),
            SURFACE_ELECTRON: (UPLOAD_FOLDER, UPLOAD_LIVE_FOLDER, UPLOAD_MAIL),
        },
    ),
}


def get_app(slug: str) -> Optional[AppSpec]:
    """Return the spec for ``slug`` or ``None`` if unknown."""
    return _APPS.get(slug)


def list_apps() -> Tuple[AppSpec, ...]:
    """All registered app specs."""
    return tuple(_APPS.values())


def _env(name: str, default: str) -> str:
    return (os.getenv(name) or default).strip().lower()


def get_active_app() -> AppSpec:
    """The app this process is deployed as, from ``LATENTLAB_APP``.

    An unset or unrecognized value falls back to the platform so a
    misconfigured deployment degrades to the flagship rather than crashing.
    """
    slug = _env(APP_ENV, DEFAULT_APP_SLUG)
    spec = _APPS.get(slug)
    if spec is None:
        logger.warning(f"Unknown {APP_ENV}={slug!r}; falling back to {DEFAULT_APP_SLUG!r}")
        return _APPS[DEFAULT_APP_SLUG]
    return spec


def get_active_surface() -> str:
    """The surface this process runs on, from ``LATENTLAB_SURFACE``.

    Defaults to ``web``; the Electron launcher sets ``electron``. Unknown
    values fall back to ``web`` (the more restrictive surface for the apps
    where it differs).
    """
    surface = _env(SURFACE_ENV, DEFAULT_SURFACE)
    if surface not in SURFACES:
        logger.warning(f"Unknown {SURFACE_ENV}={surface!r}; falling back to {DEFAULT_SURFACE!r}")
        return DEFAULT_SURFACE
    return surface


def allowed_upload_methods(
    app: Optional[AppSpec] = None, surface: Optional[str] = None
) -> Tuple[str, ...]:
    """Upload methods enabled for (app, surface); defaults to the active pair."""
    spec = app or get_active_app()
    return spec.allowed_upload_methods(surface or get_active_surface())


def is_upload_method_allowed(
    method: str, app: Optional[AppSpec] = None, surface: Optional[str] = None
) -> bool:
    """Whether ``method`` (a canonical token) is enabled for (app, surface)."""
    return method in allowed_upload_methods(app, surface)

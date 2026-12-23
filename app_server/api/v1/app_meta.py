"""Active branded-app discovery (ADR-074).

A deployment is exactly one branded app on exactly one surface, both fixed
at process start (``LATENTLAB_APP`` / ``LATENTLAB_SURFACE``). The client
reads this once so the upload page renders exactly the tab set the server
will accept — the allowlist here is the same one ``app_gating`` enforces.

  GET /v1/app   (no auth)

Public on purpose: it carries no secrets, and the landing page of a
signed-out visitor needs the display name and theme too.
"""

from __future__ import annotations

import os

from fastapi import APIRouter

from shared.app_registry import (
    allowed_upload_methods,
    get_active_app,
    get_active_surface,
)
from shared.auth.registration import registration_enabled
from shared.email_tasks.sender import email_configured

router = APIRouter(prefix="/app", tags=["app"])


@router.get("")
def get_active_app_meta() -> dict:
    """Branding + capability surface for this deployment."""
    app = get_active_app()
    surface = get_active_surface()
    return {
        "slug": app.slug,
        "name": app.name,
        "display_name": app.display_name,
        "tagline": app.tagline,
        "default_theme": app.default_theme,
        "surface": surface,
        "allowed_upload_methods": list(allowed_upload_methods(app, surface)),
        # Where this product's installer lives (filescape's DMG). Deploy-time
        # config so a release can be pointed at without a rebuild; null when
        # unset, and the landing renders an inert "coming soon" instead of a
        # dead link.
        "download_url": (os.getenv("FILESCAPE_DMG_URL") or "").strip() or None,
        # A public dataset the landing may offer as "Explore a sample map"
        # (Algorithmic Mirror). Deploy-time config; null = the link is not
        # rendered, so it is never a dead end.
        "sample_dataset_slug": (os.getenv("MIRROR_SAMPLE_DATASET_SLUG") or "").strip() or None,
        # Whether this deployment can send mail (SendGrid or SMTP), so the
        # Mirror upload screen only promises "we'll email you" when it can.
        "email_notifications": email_configured(),
        # Whether visitors may create their own accounts
        # (LATENTLAB_ALLOW_REGISTRATION; false → /v1/auth/register is 403).
        "allow_registration": registration_enabled(),
    }

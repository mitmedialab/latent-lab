"""Whether this deployment lets visitors create their own accounts.

``LATENTLAB_ALLOW_REGISTRATION`` (default ``true``): ``false`` turns
``POST /v1/auth/register`` into a 403 and is published as
``allow_registration`` on ``GET /v1/app`` so the sign-in screens can hide
the "create account" path. Accounts are then provisioned by an admin
(``make user ...``) or arrive through tenant SSO (ADR-053).
"""

from __future__ import annotations

import os

ENV_NAME = "LATENTLAB_ALLOW_REGISTRATION"
_OFF_VALUES = {"0", "false", "no", "off", "disabled"}


def registration_enabled() -> bool:
    raw = (os.environ.get(ENV_NAME) or "").strip().lower()
    if not raw:
        return True
    return raw not in _OFF_VALUES

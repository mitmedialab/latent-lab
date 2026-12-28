"""Service-to-service token derived from the deployment's ``AUTH_SECRET``.

Two internal callers need to prove they are part of this deployment and not
an arbitrary network client:

* the Next.js server (the NextAuth adapter in ``client/src/lib/fastapi-adapter.ts``)
  calling the app server's user-directory routes, and
* the app server calling the processing server's control routes
  (``/sync-now/{id}``, ``/stop-watching/{id}``).

Both sides already share ``AUTH_SECRET`` (the NextAuth JWT secret, verified by
PyJWT on the app server), so the token is an HMAC-SHA256 of a fixed purpose
string under that secret.  It is a bearer credential for an internal network,
not a session: rotate ``AUTH_SECRET`` to rotate it.

The TypeScript side computes the same value with::

    createHmac('sha256', process.env.AUTH_SECRET).update('latentlab-internal-v1').digest('hex')

and sends it in the ``X-Latentlab-Internal`` header.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Optional

HEADER_NAME = "X-Latentlab-Internal"
_PURPOSE = b"latentlab-internal-v1"


def _secret() -> bytes:
    return (os.environ.get("AUTH_SECRET") or "").strip().encode("utf-8")


def internal_token() -> Optional[str]:
    """The token this deployment expects, or ``None`` when ``AUTH_SECRET`` is unset."""
    secret = _secret()
    if not secret:
        return None
    return hmac.new(secret, _PURPOSE, hashlib.sha256).hexdigest()


def verify_internal_token(presented: Optional[str]) -> bool:
    """Constant-time check of a presented token against :func:`internal_token`.

    ``False`` when ``AUTH_SECRET`` is unset (nothing can be verified), when no
    token was presented, or when it does not match.
    """
    expected = internal_token()
    if not expected or not presented:
        return False
    return hmac.compare_digest(expected, presented.strip())

"""content_links_private_bucket

The object store is private since ADR-083: nothing in the bucket is readable
by plain URL, and a dataset's stored files are served by the app server
under the dataset's access rules at ``/dataset/<slug>/files/<filename>``.
Every object of a folder dataset ingested before that carries a ``link``
straight into the bucket —
``http://<store host>/<bucket>/data/<slug>/content/<file>`` on a self-hosted
store, ``https://storage.googleapis.com/<bucket>/data/<slug>/content/<file>``
on GCS — which the browser can no longer open. This rewrites those links to
the app-server path.

Only a link whose ``data/<slug>/content/`` segment names the object's OWN
dataset is rewritten (the slug is joined from ``dataset``); a link that
merely looks like one but points at another dataset, or at anything else,
is user data and is left alone. The filename keeps the percent-encoding the
API path uses (``shared.storage.content_links.content_link``) — the legacy
link encoded the whole key with ``/`` kept, the API path encodes the bare
name; ``tests/test_content_links.py`` keeps this module's pattern and the
shared one in step. Rows are rewritten in id-ordered batches through plain
SQL so the migration runs on any dialect without a vendor regexp.

Not reversible: the store host the old links carried is not recorded
anywhere, and the app server serves the files either way; a downgrade
leaves the API paths in place.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-30
"""

from __future__ import annotations

import re
from typing import Optional, Sequence, Union
from urllib.parse import quote, unquote, urlsplit

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8d9e0f1a2b3"
down_revision: Union[str, None] = "b7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Same shape as shared.storage.content_links._LEGACY_PATH_RE.
LEGACY_PATH_RE = re.compile(r"^/[^/]+/data/(?P<slug>[^/]+)/content/(?P<name>[^/]+)$")
BATCH = 2000


def rewrite_legacy_link(link: object, slug: str) -> Optional[str]:
    """The API path for ``link`` when it is a legacy URL into the bucket for
    a file of the dataset with ``slug``; None when it is anything else."""
    if not isinstance(link, str):
        return None
    parts = urlsplit(link.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    match = LEGACY_PATH_RE.match(parts.path or "")
    if match is None or match.group("slug") != slug:
        return None
    name = unquote(match.group("name"))
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    if any(ch in name for ch in "\x00\r\n"):
        return None
    return f"/dataset/{slug}/files/{quote(name, safe='')}"


def upgrade() -> None:
    conn = op.get_bind()
    select_batch = sa.text(
        "SELECT o.id, o.link, d.slug FROM object AS o JOIN dataset AS d ON d.id = o.dataset_id "
        "WHERE o.id > :after AND (o.link LIKE 'http://%/data/%/content/%' "
        "OR o.link LIKE 'https://%/data/%/content/%') ORDER BY o.id LIMIT :limit"
    )
    update = sa.text("UPDATE object SET link = :link WHERE id = :id")
    after = 0
    rewritten = 0
    while True:
        rows = conn.execute(select_batch, {"after": after, "limit": BATCH}).fetchall()
        if not rows:
            break
        updates = []
        for row_id, link, slug in rows:
            new_link = rewrite_legacy_link(link, slug)
            if new_link is not None and new_link != link:
                updates.append({"id": int(row_id), "link": new_link})
        if updates:
            conn.execute(update, updates)
            rewritten += len(updates)
        after = int(rows[-1][0])
    if rewritten:
        print(f"content_links_private_bucket: rewrote {rewritten} object link(s) to the app-server path")


def downgrade() -> None:
    # The API paths keep working on every release that has the file route;
    # the store URLs they replaced cannot be reconstructed.
    pass

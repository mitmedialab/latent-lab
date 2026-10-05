"""widen_tenant_hmac_secret (ADR-057 D.2)

The HMAC secret column was sized for the plaintext 64-char hex
secret. With ADR-057's encryption-at-rest the stored value is a
Fernet token (``"enc::"`` envelope + base64) running ~189 chars
for the same secret — overflows ``String(128)``.

Widens to ``Text`` (unbounded) to fit encrypted blobs of any
plausible size, and to give headroom for the MultiFernet key
rotation flow where re-encrypted values can grow modestly.

Plaintext / pre-D.2 deployments are unaffected — the existing
short values fit Text just the same as String(128).

Revision ID: d2e3f4a5b6c7
Revises: c0d1e2f3a4b5
Create Date: 2026-05-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, None] = "c0d1e2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "tenant", "hmac_secret",
        existing_type=sa.String(128),
        type_=sa.Text(),
        existing_nullable=False,
    )


def downgrade() -> None:
    # Best-effort revert. Production rows post-D.2 contain encrypted
    # blobs ~189 chars wide — those would be truncated if shrunk back
    # to String(128). Only safe to downgrade *before* D.2's encrypt
    # migration runs.
    op.alter_column(
        "tenant", "hmac_secret",
        existing_type=sa.Text(),
        type_=sa.String(128),
        existing_nullable=False,
    )

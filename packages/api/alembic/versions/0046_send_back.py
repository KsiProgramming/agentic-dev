"""Choose which findings go back (13.12): `approvals.send_back`, the fingerprints of the review
findings an approver sent back to the writer at a gate with `review`. NULL for every other approval.

Revision ID: 0046_send_back
Revises: 0045_feature_passes
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0046_send_back"
down_revision: str | None = "0045_feature_passes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("send_back", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("approvals", "send_back")

"""The share of the agent's lines a person edited at a gate (14.3).

`approvals.edit_counts` holds the counts of one approved gate, `runs.edit_counts` the totals of a
run. Both are NULL for older rows and for runs with no counted approval.

Revision ID: 0057_edit_counts
Revises: 0056_branch_commit_log
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0057_edit_counts"
down_revision: str | None = "0056_branch_commit_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("approvals", "runs"):
        op.add_column(
            table,
            sa.Column("edit_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )


def downgrade() -> None:
    for table in ("runs", "approvals"):
        op.drop_column(table, "edit_counts")

"""The run record in the repo (14.5).

`workspaces.run_record` is the workspace's setting (`{enabled, include_prompts}`; NULL is off),
`runs.run_record` the setting a run was created with plus the outcome the event sink fills in, and
`approvals.approved_writes` the optional writes an approval listed. All NULL for older rows.

Revision ID: 0059_run_record
Revises: 0058_run_questions
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0059_run_record"
down_revision: str | None = "0058_run_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("workspaces", "runs"):
        op.add_column(
            table,
            sa.Column("run_record", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )
    op.add_column(
        "approvals",
        sa.Column("approved_writes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("approvals", "approved_writes")
    for table in ("runs", "workspaces"):
        op.drop_column(table, "run_record")

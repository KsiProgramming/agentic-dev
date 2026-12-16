"""A Markdown goal file on an Architect draft or chat turn (9.11).

`architect_drafts.goal_file` holds `{source, name, path, ref, size, sha256, text}`, as a run's spec
file does (7.7), with the text: at most 64 KB, so it stays small enough to keep on the row.

Revision ID: 0055_architect_goal_file
Revises: 0054_workspace_templates
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055_architect_goal_file"
down_revision: str | None = "0054_workspace_templates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "architect_drafts",
        sa.Column("goal_file", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("architect_drafts", "goal_file")

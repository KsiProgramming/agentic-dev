"""The commits of a saved branch version, with their trailers (14.1).

`run_branches.commit_log` holds up to 50 commits, newest first, as `[{sha, subject, trailers:
[{key, value}]}]`, read from git when the version was saved. A version saved before 14.1 has none.

Revision ID: 0056_branch_commit_log
Revises: 0055_architect_goal_file
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056_branch_commit_log"
down_revision: str | None = "0055_architect_goal_file"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "run_branches",
        sa.Column("commit_log", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("run_branches", "commit_log")

"""Rate a run (9.9): `run_ratings`, one up or down rating, with a note, per ended run.

Revision ID: 0053_run_ratings
Revises: 0052_run_learning
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053_run_ratings"
down_revision: str | None = "0052_run_learning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "run_ratings",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("value", sa.String(4), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "rated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("value IN ('up', 'down')", name="ck_run_ratings_value"),
        sa.CheckConstraint("char_length(note) <= 500", name="ck_run_ratings_note"),
    )


def downgrade() -> None:
    op.drop_table("run_ratings")

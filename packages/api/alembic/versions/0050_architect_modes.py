"""Architect modes (9.7): Manual and Autonomous.

`architect_drafts` gains the budget an Autonomous draft was given, what its hand-off decided
(`launch`) and the run it started (`run_id`, unique), and a check that `mode` is one of the three.
`architect_threads` gains `mode`. `runs` gains the draft that started it (`trigger` `architect`).
A workspace's policy gains `allow_autonomous`, off by default. Existing drafts read as `assisted`.

Revision ID: 0050_architect_modes
Revises: 0049_architect_threads
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0050_architect_modes"
down_revision: str | None = "0049_architect_threads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("architect_drafts", sa.Column("budget_usd", sa.Numeric(16, 8), nullable=True))
    op.add_column("architect_drafts", sa.Column("launch", postgresql.JSONB(), nullable=True))
    op.add_column(
        "architect_drafts",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id"), nullable=True, unique=True),
    )
    op.create_check_constraint(
        "ck_architect_drafts_mode",
        "architect_drafts",
        "mode IN ('manual', 'assisted', 'autonomous')",
    )
    op.add_column(
        "architect_threads",
        sa.Column("mode", sa.String(16), server_default="assisted", nullable=False),
    )
    op.create_check_constraint(
        "ck_architect_threads_mode", "architect_threads", "mode IN ('manual', 'assisted')"
    )
    op.add_column(
        "runs", sa.Column("architect_draft_id", sa.Uuid(), sa.ForeignKey("architect_drafts.id"))
    )
    op.add_column(
        "workspace_policies",
        sa.Column("allow_autonomous", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("workspace_policies", "allow_autonomous")
    op.drop_column("runs", "architect_draft_id")
    op.drop_constraint("ck_architect_threads_mode", "architect_threads", type_="check")
    op.drop_column("architect_threads", "mode")
    op.drop_constraint("ck_architect_drafts_mode", "architect_drafts", type_="check")
    op.drop_column("architect_drafts", "run_id")
    op.drop_column("architect_drafts", "launch")
    op.drop_column("architect_drafts", "budget_usd")

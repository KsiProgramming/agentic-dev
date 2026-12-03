"""Learn from runs (9.9): one record per ended run.

`run_learning` holds what a run left behind when it ended: the workflow version it ran, how many
adaptations it took, the Architect draft its workflow came from and how many of that draft's ops
were accepted, the ops people made after that, the decisions at its gates and its outcome. The
sink writes it in the transaction of the end event. No row is made for a run that ended before
this migration.

Revision ID: 0052_run_learning
Revises: 0051_runtime_adaptation
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0052_run_learning"
down_revision: str | None = "0051_runtime_adaptation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "run_learning",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=True),
        sa.Column("workflow_version", sa.Integer(), nullable=True),
        sa.Column("spec_revision", sa.Integer(), nullable=False),
        sa.Column("adaptations", postgresql.JSONB(), nullable=False),
        sa.Column("draft_id", sa.Uuid(), sa.ForeignKey("architect_drafts.id"), nullable=True),
        sa.Column("draft_ops_proposed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("draft_ops_accepted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("person_ops", postgresql.JSONB(), nullable=False),
        sa.Column("gates", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("pr_opened", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("active_ms", sa.BigInteger(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(16, 8), server_default="0", nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('completed', 'failed', 'cancelled', 'expired')",
            name="ck_run_learning_status",
        ),
    )
    op.create_index(
        "ix_run_learning_workflow",
        "run_learning",
        ["workspace_id", "workflow_id", "workflow_version"],
    )


def downgrade() -> None:
    op.drop_index("ix_run_learning_workflow", table_name="run_learning")
    op.drop_table("run_learning")

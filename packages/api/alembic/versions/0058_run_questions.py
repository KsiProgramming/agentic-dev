"""Questions asked of a run (14.4): `run_questions`, a queued worker job whose cost belongs to the
workspace, and `run_question_events`, its agent events, append only.

Revision ID: 0058_run_questions
Revises: 0057_edit_counts
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0058_run_questions"
down_revision: str | None = "0057_edit_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "run_questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("anchor", postgresql.JSONB(), nullable=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column(
            "copilot_connection_id",
            sa.Uuid(),
            sa.ForeignKey("github_user_connections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("failure", sa.String(32), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("citations", postgresql.JSONB(), nullable=True),
        sa.Column("turns_read", postgresql.JSONB(), nullable=True),
        sa.Column("dropped_citations", sa.Integer(), server_default="0", nullable=False),
        sa.Column("usage", postgresql.JSONB(), nullable=True),
        sa.Column("as_of_seq", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("run_id", "position", name="uq_run_questions_run_id_position"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'answered', 'failed')",
            name="ck_run_questions_status",
        ),
    )
    op.create_index(
        "ix_run_questions_live_lease",
        "run_questions",
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "ix_run_questions_workspace_finished", "run_questions", ["workspace_id", "finished_at"]
    )
    op.create_table(
        "run_question_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("question_id", sa.Uuid(), sa.ForeignKey("run_questions.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("question_id", "seq", name="uq_run_question_events_question_id_seq"),
    )


def downgrade() -> None:
    op.drop_table("run_question_events")
    op.drop_index("ix_run_questions_workspace_finished", table_name="run_questions")
    op.drop_index("ix_run_questions_live_lease", table_name="run_questions")
    op.drop_table("run_questions")

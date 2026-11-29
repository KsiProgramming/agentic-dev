"""Architect drafts (9.4): `architect_drafts`, a goal the Architect drafts a workflow for as a
queued worker job, and `architect_draft_events`, the draft's agent events, append only.

Revision ID: 0048_architect_drafts
Revises: 0047_repo_profiles
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0048_architect_drafts"
down_revision: str | None = "0047_repo_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "architect_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("base_name", sa.String(255), nullable=True),
        sa.Column("base_workflow_id", sa.String(64), nullable=True),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("mode", sa.String(16), server_default="assisted", nullable=False),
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
        sa.Column("result", postgresql.JSONB(), nullable=True),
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
        sa.Column("accepted_workflow_id", sa.String(64), nullable=True),
        sa.Column("accepted_version", sa.Integer(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(base_name IS NULL) <> (base_workflow_id IS NULL)", name="ck_architect_drafts_base"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'valid', 'invalid', 'no_proposal', 'failed')",
            name="ck_architect_drafts_status",
        ),
    )
    op.create_index(
        "ix_architect_drafts_workspace_created",
        "architect_drafts",
        ["workspace_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_architect_drafts_live_lease",
        "architect_drafts",
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "architect_draft_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("draft_id", sa.Uuid(), sa.ForeignKey("architect_drafts.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("draft_id", "seq", name="uq_architect_draft_events_draft_id_seq"),
    )


def downgrade() -> None:
    op.drop_table("architect_draft_events")
    op.drop_index("ix_architect_drafts_live_lease", table_name="architect_drafts")
    op.drop_index("ix_architect_drafts_workspace_created", table_name="architect_drafts")
    op.drop_table("architect_drafts")

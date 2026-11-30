"""Architect threads (9.5): a conversation with the Architect, each turn a draft.

`architect_threads` holds the workflow, repo and provider of a conversation. `architect_drafts`
gains the thread, the kind of turn (`goal` or `message`), the unsaved edits its base included
(`pending_ops`), the person's decision on its proposal, and the `answered` status. Every existing
draft gets a thread of its own, bound to the workflow it became or edited.

Revision ID: 0049_architect_threads
Revises: 0048_architect_drafts
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0049_architect_threads"
down_revision: str | None = "0048_architect_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUS = "status IN ('queued', 'running', 'valid', 'invalid', 'no_proposal', 'failed')"
NEW_STATUS = (
    "status IN ('queued', 'running', 'valid', 'invalid', 'no_proposal', 'answered', 'failed')"
)


def upgrade() -> None:
    op.create_table(
        "architect_threads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=True),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column(
            "copilot_connection_id",
            sa.Uuid(),
            sa.ForeignKey("github_user_connections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_architect_threads_workflow",
        "architect_threads",
        ["workspace_id", "workflow_id", sa.text("created_at DESC")],
    )

    op.add_column("architect_drafts", sa.Column("thread_id", sa.Uuid(), nullable=True))
    op.add_column(
        "architect_drafts",
        sa.Column("kind", sa.String(8), server_default="goal", nullable=False),
    )
    op.add_column("architect_drafts", sa.Column("pending_ops", postgresql.JSONB(), nullable=True))
    op.add_column("architect_drafts", sa.Column("decision", postgresql.JSONB(), nullable=True))
    op.add_column(
        "architect_drafts", sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True)
    )

    # Backfill: one thread per existing draft.
    op.execute("UPDATE architect_drafts SET thread_id = gen_random_uuid()")
    op.execute(
        """
        INSERT INTO architect_threads
            (id, workspace_id, workflow_id, repo, provider, model, copilot_connection_id,
             created_at)
        SELECT thread_id, workspace_id, COALESCE(accepted_workflow_id, base_workflow_id), repo,
               provider, model, copilot_connection_id, created_at
        FROM architect_drafts
        """
    )

    op.alter_column("architect_drafts", "thread_id", nullable=False)
    op.create_foreign_key(
        "fk_architect_drafts_thread_id",
        "architect_drafts",
        "architect_threads",
        ["thread_id"],
        ["id"],
    )
    op.create_index("ix_architect_drafts_thread", "architect_drafts", ["thread_id", "created_at"])
    op.create_check_constraint(
        "ck_architect_drafts_kind", "architect_drafts", "kind IN ('goal', 'message')"
    )
    op.drop_constraint("ck_architect_drafts_status", "architect_drafts", type_="check")
    op.create_check_constraint("ck_architect_drafts_status", "architect_drafts", NEW_STATUS)


def downgrade() -> None:
    op.execute(
        "DELETE FROM architect_draft_events WHERE draft_id IN "
        "(SELECT id FROM architect_drafts WHERE kind = 'message' OR status = 'answered')"
    )
    op.execute("DELETE FROM architect_drafts WHERE kind = 'message' OR status = 'answered'")
    op.drop_constraint("ck_architect_drafts_status", "architect_drafts", type_="check")
    op.create_check_constraint("ck_architect_drafts_status", "architect_drafts", OLD_STATUS)
    op.drop_constraint("ck_architect_drafts_kind", "architect_drafts", type_="check")
    op.drop_index("ix_architect_drafts_thread", table_name="architect_drafts")
    op.drop_constraint("fk_architect_drafts_thread_id", "architect_drafts", type_="foreignkey")
    for column in ("decided_at", "decision", "pending_ops", "kind", "thread_id"):
        op.drop_column("architect_drafts", column)
    op.drop_index("ix_architect_threads_workflow", table_name="architect_threads")
    op.drop_table("architect_threads")
